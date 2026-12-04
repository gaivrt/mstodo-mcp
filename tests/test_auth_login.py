"""Tests for signing in and out with mstodo_mcp.auth.Auth, and for reading the account."""

import msal
import pytest
from auth_helpers import ME, account, cache_event, make_config, tokens
from auth_helpers import app as app
from auth_helpers import signed_in as signed_in

from mstodo_mcp import auth as auth_module
from mstodo_mcp.auth import Auth, AuthError, NotSignedIn


def test_login_interactive_returns_username_and_keeps_only_that_account(signed_in, app):
    app.accounts.append(account("twin", "new@example.com"))  # same username, another account
    app.will_sign_in("new", "new@example.com")

    assert signed_in.login_interactive(timeout=42) == "new@example.com"

    assert app.accounts == [account("new", "new@example.com")]
    # No port is passed, so MSAL lets the system pick the loopback port.
    assert app.calls == [
        ("interactive", ["Tasks.ReadWrite"], {"prompt": "select_account", "timeout": 42})
    ]


def test_login_interactive_waits_three_minutes_by_default(signed_in, app):
    app.will_sign_in("me", "me@example.com")

    assert signed_in.login_interactive() == "me@example.com"

    assert app.calls[0][2]["timeout"] == 180
    assert app.accounts == [ME]


def test_token_after_login_is_requested_for_the_new_account(signed_in, app):
    app.will_sign_in("new", "new@example.com")
    app.silent = [tokens(uid="new", access_token="AT-new")]

    signed_in.login_interactive()

    assert signed_in.token() == "AT-new"
    assert app.calls[-1][2] == account("new", "new@example.com")


def test_login_interactive_failure_carries_the_msal_description(signed_in, app):
    app.login_result = {
        "error": "access_denied",
        "error_description": "AADSTS65004: User declined to consent.",
    }

    with pytest.raises(AuthError, match="AADSTS65004") as error:
        signed_in.login_interactive()

    assert not isinstance(error.value, NotSignedIn)
    assert app.accounts == [ME]


@pytest.mark.parametrize(
    "failure",
    [
        msal.BrowserInteractionTimeoutError("User did not complete the flow in time"),
        ValueError("state mismatch"),
        OSError("connection reset"),
    ],
)
def test_login_interactive_exceptions_become_auth_errors(signed_in, app, failure):
    app.login_result = failure

    with pytest.raises(AuthError, match=str(failure)):
        signed_in.login_interactive()

    assert app.accounts == [ME]


def test_login_removes_nothing_when_the_new_account_cannot_be_identified(signed_in, app):
    app.will_sign_in("new", "new@example.com")
    del app.login_result["client_info"]

    with pytest.raises(AuthError):
        signed_in.login_interactive()

    assert ME in app.accounts


def test_login_identifies_the_account_by_the_key_real_msal_caches_it_under():
    # FakeApp invents its account keys; this pins the format to the real token cache.
    response = tokens("uid-1")
    cache = msal.TokenCache()

    cache.add(cache_event(response))

    cached = cache.search(msal.TokenCache.CredentialType.ACCOUNT)
    assert [entry["home_account_id"] for entry in cached] == ["uid-1.tenant"]
    assert auth_module._home_account_id(response) == "uid-1.tenant"


def test_login_device_shows_the_prompt_before_waiting(signed_in, app):
    app.will_sign_in("new", "new@example.com")
    shown = []

    def show(message):
        shown.append((message, [call[0] for call in app.calls]))

    assert signed_in.login_device(show) == "new@example.com"

    assert shown == [(app.flow["message"], ["device_flow"])]
    assert app.calls == [("device_flow", ["Tasks.ReadWrite"]), ("device_token", app.flow)]
    assert app.accounts == [account("new", "new@example.com")]


def test_login_device_reports_a_flow_that_cannot_start(signed_in, app):
    app.flow = {
        "error": "invalid_client",
        "error_description": "AADSTS7000218: client_assertion or client_secret required.",
    }
    shown = []

    with pytest.raises(AuthError, match="AADSTS7000218"):
        signed_in.login_device(shown.append)

    assert shown == []
    assert [call[0] for call in app.calls] == ["device_flow"]


def test_login_device_failure_carries_the_msal_description(signed_in, app):
    app.login_result = {
        "error": "expired_token",
        "error_description": "AADSTS70020: The device code has expired.",
    }

    with pytest.raises(AuthError, match="AADSTS70020"):
        signed_in.login_device(lambda message: None)

    assert app.accounts == [ME]


def test_logout_removes_every_account(signed_in, app):
    app.accounts.append(account("other", "other@example.com"))

    assert signed_in.logout() is True

    assert app.accounts == []
    with pytest.raises(NotSignedIn):
        signed_in.token()


def test_logout_when_nobody_is_signed_in(tmp_path, app):
    assert Auth(make_config(tmp_path)).logout() is False


def test_username(tmp_path, signed_in, app):
    assert signed_in.username() == "me@example.com"

    app.accounts = []
    assert signed_in.username() is None


def test_nothing_is_written_to_stdout(signed_in, app, capsys):
    app.will_sign_in("me", "me@example.com")
    app.silent = [tokens()]

    signed_in.login_interactive()
    signed_in.login_device(lambda message: None)
    signed_in.token()
    signed_in.username()
    signed_in.logout()

    assert capsys.readouterr().out == ""
