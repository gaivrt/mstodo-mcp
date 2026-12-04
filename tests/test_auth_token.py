"""Tests for mstodo_mcp.auth.Auth.token."""

import json
import threading
import time
import types

import msal
import msal_extensions
import pytest
from auth_helpers import HINT, ME, cache_event, make_config, tokens
from auth_helpers import app as app
from auth_helpers import signed_in as signed_in

from mstodo_mcp.auth import Auth, AuthError, NotSignedIn


def test_token_asks_msal_for_the_signed_in_account(signed_in, app):
    app.silent = [tokens()]

    assert signed_in.token() == "AT-1"
    assert app.calls == [("silent", ["Tasks.ReadWrite"], ME, False)]


def test_every_call_asks_msal_and_keeps_no_copy_of_the_token(signed_in, app):
    # MSAL serves a still-valid token from its own cache. A copy kept here would hide
    # what another process does to that cache.
    app.silent = [tokens(access_token="AT-1"), tokens(access_token="AT-2")]

    assert signed_in.token() == "AT-1"
    assert signed_in.token() == "AT-2"
    assert len(app.calls) == 2


def test_force_refresh_is_passed_to_msal_for_that_call_only(signed_in, app):
    app.silent = [tokens(access_token=name) for name in ("AT-1", "AT-2", "AT-2")]

    assert signed_in.token() == "AT-1"
    assert signed_in.token(force_refresh=True) == "AT-2"
    assert signed_in.token() == "AT-2"
    assert [call[3] for call in app.calls] == [False, True, False]


def test_concurrent_callers_reach_msal_one_at_a_time(signed_in, app):
    # One at a time: the first caller refreshes an expired token over the network, and
    # the ones waiting behind it then get that token from MSAL's cache.
    app.silent = [tokens()] * 8
    app.silent_delay = 0.01
    results = []
    threads = [threading.Thread(target=lambda: results.append(signed_in.token())) for _ in range(8)]

    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results == ["AT-1"] * 8
    assert app.silent_peak == 1
    assert len(app.created) == 1


def test_token_without_an_account_raises_not_signed_in(tmp_path, app):
    with pytest.raises(NotSignedIn) as error:
        Auth(make_config(tmp_path)).token()

    assert HINT in str(error.value)
    assert app.calls == []


def test_token_with_nothing_usable_in_the_cache_raises_not_signed_in(signed_in, app):
    app.silent = [None]

    with pytest.raises(NotSignedIn) as error:
        signed_in.token()

    assert HINT in str(error.value)


@pytest.mark.parametrize("code", ["invalid_grant", "interaction_required"])
def test_refresh_that_needs_a_new_sign_in_raises_not_signed_in(signed_in, app, code):
    app.silent = [{"error": code, "error_description": "AADSTS700082: refresh token expired"}]

    with pytest.raises(NotSignedIn) as error:
        signed_in.token()

    assert HINT in str(error.value)
    assert "AADSTS700082" in str(error.value)


def test_other_msal_errors_raise_auth_error(signed_in, app):
    app.silent = [{"error": "temporarily_unavailable", "error_description": "AADSTS90033: busy"}]

    with pytest.raises(AuthError, match="AADSTS90033") as error:
        signed_in.token()

    assert not isinstance(error.value, NotSignedIn)


def test_error_without_description_falls_back_to_the_error_code(signed_in, app):
    app.silent = [{"error": "server_error"}]

    with pytest.raises(AuthError, match="server_error"):
        signed_in.token()


def test_network_failure_raises_auth_error_and_is_not_remembered(signed_in, app):
    app.silent = [OSError("connection reset"), tokens()]

    with pytest.raises(AuthError, match="connection reset") as error:
        signed_in.token()

    assert not isinstance(error.value, NotSignedIn)
    assert signed_in.token() == "AT-1"


# --- changes made by another process ----------------------------------------------------
# Two Auth objects on one data directory stand for the server and a terminal command.
# They run the real MSAL application on a real cache file, without network or browser.

METADATA = {  # serves as the OpenID configuration and as the instance discovery document
    "authorization_endpoint": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
    "token_endpoint": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
    "metadata": [],
}


class OfflineHttp:
    """Answers the metadata lookups that the MSAL application makes."""

    def get(self, url, **kwargs):
        return types.SimpleNamespace(status_code=200, text=json.dumps(METADATA))


def no_encryption(location):
    raise RuntimeError("these tests keep the token cache in a plain file")


def sign_in(uid: str, username: str, access_token: str) -> dict:
    """The token response of a browser sign-in as this account."""
    return tokens(uid, access_token) | {"id_token_claims": {"preferred_username": username}}


def tick() -> None:
    """Wait until the clock has visibly moved on.

    The persisted cache reads its file again when the file is newer than its last read,
    so a change in the same clock tick as that read would go unnoticed.
    """
    time.sleep(0.05)


@pytest.fixture
def browser(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Make Auth run the real MSAL application offline, with a plain file as its cache.

    Each interactive sign-in succeeds with the next response in the returned list.
    """
    responses: list[dict] = []

    class OfflineApp(msal.PublicClientApplication):
        def __init__(self, client_id, **kwargs):
            super().__init__(client_id, http_client=OfflineHttp(), **kwargs)

        def acquire_token_interactive(self, scopes, **kwargs):
            response = responses.pop(0)
            self.token_cache.add(cache_event(response))  # as MSAL does after a sign-in
            return response

    monkeypatch.setattr(msal, "PublicClientApplication", OfflineApp)
    monkeypatch.setattr(msal_extensions, "build_encrypted_persistence", no_encryption)
    return responses


def test_sign_in_and_sign_out_elsewhere_are_seen_by_the_next_call(tmp_path, browser):
    config = make_config(tmp_path, allow_plaintext_cache=True)
    server, terminal = Auth(config), Auth(config)
    browser.append(sign_in("me", "me@example.com", "AT-me"))
    with pytest.raises(NotSignedIn):
        server.token()

    tick()
    assert terminal.login_interactive() == "me@example.com"
    assert server.token() == "AT-me"

    tick()
    assert terminal.logout() is True
    with pytest.raises(NotSignedIn):
        server.token()


def test_sign_in_as_another_account_elsewhere_is_seen_by_the_next_call(tmp_path, browser):
    config = make_config(tmp_path, allow_plaintext_cache=True)
    server, terminal = Auth(config), Auth(config)
    browser.append(sign_in("old", "old@example.com", "AT-old"))
    browser.append(sign_in("new", "new@example.com", "AT-new"))
    terminal.login_interactive()
    assert server.token() == "AT-old"

    tick()
    assert terminal.login_interactive() == "new@example.com"

    assert server.token() == "AT-new"
    assert server.username() == "new@example.com"
