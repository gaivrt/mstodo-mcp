"""Tests for how mstodo_mcp.auth sets up MSAL: the application and its token cache."""

import os
import stat
import sys

import msal
import msal_extensions
import pytest
from auth_helpers import CLIENT_ID, FakeApp, cache_event, make_config, tokens
from auth_helpers import app as app

from mstodo_mcp.auth import Auth, AuthError, NotSignedIn

# --- construction and configuration ---------------------------------------------------


def test_constructor_does_no_io(tmp_path, app):
    config = make_config(tmp_path)

    Auth(config)

    assert app.created == []
    assert app.cache_locations == []
    assert not config.data_dir.exists()


def test_application_is_built_once_from_the_config(tmp_path, app):
    config = make_config(tmp_path, authority="https://login.microsoftonline.com/consumers")
    auth = Auth(config)

    auth.username()
    auth.username()

    [(client_id, kwargs)] = app.created
    assert client_id == CLIENT_ID
    assert kwargs["authority"] == "https://login.microsoftonline.com/consumers"
    assert isinstance(kwargs["token_cache"], msal_extensions.PersistedTokenCache)
    assert kwargs["token_cache"].is_encrypted is True
    assert app.cache_locations == [str(config.token_cache_path)]


@pytest.mark.parametrize(
    "use",
    [
        lambda auth: auth.token(),
        lambda auth: auth.login_interactive(),
        lambda auth: auth.login_device(print),
        lambda auth: auth.logout(),
    ],
    ids=["token", "login_interactive", "login_device", "logout"],
)
def test_missing_client_id_is_explained_when_first_needed(tmp_path, app, use):
    auth = Auth(make_config(tmp_path, client_id=None))

    with pytest.raises(AuthError) as error:
        use(auth)

    assert not isinstance(error.value, NotSignedIn)
    assert "mstodo-mcp login --client-id <ID>" in str(error.value)
    assert "MSTODO_CLIENT_ID" in str(error.value)
    assert app.created == []
    assert app.cache_locations == []


def test_username_is_none_without_client_id(tmp_path, app):
    assert Auth(make_config(tmp_path, client_id=None)).username() is None
    assert app.created == []


def test_failure_to_build_the_application_is_reported_and_retried(tmp_path, app, monkeypatch):
    attempts = []

    def flaky(client_id, **kwargs):
        attempts.append(client_id)
        if len(attempts) == 1:
            raise ValueError("Unable to get authority configuration")
        return app(client_id, **kwargs)

    monkeypatch.setattr(msal, "PublicClientApplication", flaky)
    auth = Auth(make_config(tmp_path))

    with pytest.raises(AuthError, match="Unable to get authority configuration"):
        auth.username()

    assert auth.username() is None
    assert len(attempts) == 2


@pytest.mark.parametrize(
    ("read_only", "scopes"), [(False, ["Tasks.ReadWrite"]), (True, ["Tasks.Read"])]
)
def test_scope_follows_read_only(tmp_path, app, read_only, scopes):
    auth = Auth(make_config(tmp_path, read_only=read_only))
    app.will_sign_in("me", "me@example.com")
    app.silent = [tokens()]

    auth.login_interactive()
    auth.login_device(lambda message: None)
    auth.token()

    requested = {call[0]: call[1] for call in app.calls}
    assert requested == {
        "interactive": scopes,
        "device_flow": scopes,
        "device_token": app.flow,
        "silent": scopes,
    }


# --- token cache persistence ----------------------------------------------------------


@pytest.mark.parametrize(
    "error",
    [
        ImportError("No module named 'gi'"),
        RuntimeError("libsecret did not perform properly"),
        ValueError("Namespace Secret not available"),
    ],
)
def test_unavailable_encryption_is_an_error_not_a_plaintext_fallback(tmp_path, app, error):
    config = make_config(tmp_path)
    app.persistence_error = error

    with pytest.raises(AuthError, match="MSTODO_ALLOW_PLAINTEXT_CACHE") as raised:
        Auth(config).token()

    assert str(error) in str(raised.value)
    assert app.created == []
    assert not config.token_cache_path.exists()


def test_plaintext_cache_is_used_only_when_explicitly_allowed(tmp_path, app):
    config = make_config(tmp_path, allow_plaintext_cache=True)
    app.persistence_error = RuntimeError("libsecret did not perform properly")

    Auth(config).username()

    cache = app.created[0][1]["token_cache"]
    assert cache.is_encrypted is False
    assert list(cache.search(msal.TokenCache.CredentialType.ACCOUNT)) == []


def test_allowing_plaintext_does_not_disable_working_encryption(tmp_path, app):
    Auth(make_config(tmp_path, allow_plaintext_cache=True)).username()

    assert app.created[0][1]["token_cache"].is_encrypted is True


@pytest.mark.skipif(os.name != "posix", reason="file modes are a POSIX concept")
@pytest.mark.parametrize("already_exists", [False, True])
def test_plaintext_cache_file_is_private_to_the_user(tmp_path, app, already_exists):
    config = make_config(tmp_path, allow_plaintext_cache=True)
    app.persistence_error = RuntimeError("libsecret did not perform properly")
    if already_exists:
        config.data_dir.mkdir()
        config.token_cache_path.write_text("{}", encoding="utf-8")
        config.token_cache_path.chmod(0o644)

    Auth(config).username()

    assert stat.S_IMODE(config.token_cache_path.stat().st_mode) == 0o600


@pytest.mark.skipif(sys.platform != "win32", reason="exercises Windows DPAPI")
def test_encrypted_persistence_round_trip_leaves_no_plaintext_on_disk(tmp_path):
    path = tmp_path / "token_cache.bin"
    secret = "refresh-token-0123456789-plaintext-marker"

    persistence = msal_extensions.build_encrypted_persistence(str(path))
    persistence.save(secret)

    assert persistence.is_encrypted is True
    assert msal_extensions.build_encrypted_persistence(str(path)).load() == secret
    on_disk = path.read_bytes()
    assert secret.encode("utf-8") not in on_disk
    assert secret.encode("utf-16-le") not in on_disk


@pytest.mark.skipif(sys.platform != "win32", reason="exercises Windows DPAPI")
def test_token_cache_uses_the_real_encrypted_backend(tmp_path, monkeypatch):
    app = FakeApp()
    monkeypatch.setattr(msal, "PublicClientApplication", app)
    config = make_config(tmp_path)

    Auth(config).username()

    cache = app.created[0][1]["token_cache"]
    assert cache.is_encrypted is True
    assert list(cache.search(msal.TokenCache.CredentialType.ACCOUNT)) == []

    cache.add(cache_event(tokens(access_token="AT-secret-marker")))
    on_disk = config.token_cache_path.read_bytes()
    assert on_disk
    assert b"AT-secret-marker" not in on_disk
    assert "AT-secret-marker".encode("utf-16-le") not in on_disk

    Auth(config).username()  # a restarted process decrypts what the first one stored
    reloaded = app.created[1][1]["token_cache"].search(msal.TokenCache.CredentialType.ACCESS_TOKEN)
    assert [entry["secret"] for entry in reloaded] == ["AT-secret-marker"]
