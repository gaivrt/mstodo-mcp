"""Shared by the auth test modules: a stand-in for the MSAL application, and test data.

A test module gets the fixtures with ``from auth_helpers import app as app``; the ``as``
form tells ruff that the import is deliberate although nothing refers to the name.
"""

import base64
import json
import time
from pathlib import Path

import msal
import msal_extensions
import pytest

from mstodo_mcp.auth import Auth
from mstodo_mcp.config import Config

CLIENT_ID = "12345678-90ab-cdef-1234-567890abcdef"
HINT = (
    "Not signed in. Run `mstodo-mcp login` in a terminal, "
    'or call the account tool with action="login".'
)
ME = {
    "home_account_id": "me.tenant",
    "environment": "login.microsoftonline.com",
    "username": "me@example.com",
}


def account(uid: str, username: str) -> dict:
    return ME | {"home_account_id": f"{uid}.tenant", "username": username}


def tokens(uid: str = "me", access_token: str = "AT-1", expires_in: int = 3600) -> dict:
    """A successful MSAL token response for the account ``uid``."""
    info = json.dumps({"uid": uid, "utid": "tenant"}).encode()
    return {
        "access_token": access_token,
        "expires_in": expires_in,
        "client_info": base64.urlsafe_b64encode(info).decode().rstrip("="),
    }


def cache_event(response: dict) -> dict:
    """What MSAL hands to its token cache after a successful token request."""
    return {
        "client_id": CLIENT_ID,
        "scope": ["Tasks.ReadWrite"],
        "token_endpoint": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
        "response": response,
    }


def make_config(tmp_path: Path, **overrides) -> Config:
    values = {
        "client_id": CLIENT_ID,
        "authority": "https://login.microsoftonline.com/common",
        "timezone": None,
        "read_only": False,
        "allow_plaintext_cache": False,
        "data_dir": tmp_path / "data",
    }
    return Config(**(values | overrides))


def play(outcome):
    """Return a scripted outcome, or raise it when it is an exception."""
    if isinstance(outcome, Exception):
        raise outcome
    return outcome


class FakePersistence:
    """The little that msal_extensions.PersistedTokenCache needs from a persistence."""

    is_encrypted = True

    def __init__(self, location: str) -> None:
        self.location = location

    def get_location(self) -> str:
        return self.location


class FakeApp:
    """Stand-in for msal.PublicClientApplication: scripted outcomes, recorded calls."""

    def __init__(self) -> None:
        self.created: list[tuple[str, dict]] = []  # constructor calls
        self.cache_locations: list = []  # build_encrypted_persistence calls
        self.persistence_error: Exception | None = None
        self.accounts: list[dict] = []
        self.calls: list[tuple] = []
        self.silent: list = []  # outcomes of successive silent acquisitions
        self.silent_delay = 0.0
        self.silent_running = 0
        self.silent_peak = 0  # most silent acquisitions that were in progress at once
        self.login_result: dict | Exception = {}
        self.login_account: dict | None = None
        self.flow: dict | Exception = {
            "user_code": "ABCD",
            "message": "Open https://microsoft.com/devicelogin and enter the code ABCD",
        }

    def __call__(self, client_id: str, **kwargs) -> "FakeApp":
        """Called in place of the msal.PublicClientApplication class."""
        self.created.append((client_id, kwargs))
        return self

    def build_persistence(self, location):
        self.cache_locations.append(location)
        if self.persistence_error:
            raise self.persistence_error
        return FakePersistence(location)

    def will_sign_in(self, uid: str, username: str) -> None:
        """Script the next login to succeed as this account."""
        self.login_result = tokens(uid)
        self.login_account = account(uid, username)

    def get_accounts(self) -> list[dict]:
        return [dict(entry) for entry in self.accounts]

    def remove_account(self, entry: dict) -> None:
        self.accounts.remove(entry)

    def acquire_token_silent_with_error(self, scopes, entry, force_refresh=False):
        self.calls.append(("silent", scopes, entry, force_refresh))
        self.silent_running += 1
        self.silent_peak = max(self.silent_peak, self.silent_running)
        time.sleep(self.silent_delay)
        self.silent_running -= 1
        return play(self.silent.pop(0))

    def acquire_token_interactive(self, scopes, **kwargs):
        self.calls.append(("interactive", scopes, kwargs))
        return self._login()

    def initiate_device_flow(self, scopes):
        self.calls.append(("device_flow", scopes))
        return play(self.flow)

    def acquire_token_by_device_flow(self, flow):
        self.calls.append(("device_token", flow))
        return self._login()

    def _login(self):
        result = play(self.login_result)
        if "access_token" in result and self.login_account not in self.accounts:
            self.accounts.append(self.login_account)  # MSAL caches the account on success
        return result


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> FakeApp:
    """Replace the MSAL application and the OS-encrypted persistence with fakes."""
    fake = FakeApp()
    monkeypatch.setattr(msal, "PublicClientApplication", fake)
    monkeypatch.setattr(msal_extensions, "build_encrypted_persistence", fake.build_persistence)
    return fake


@pytest.fixture
def signed_in(tmp_path: Path, app: FakeApp) -> Auth:
    """An Auth whose cache already holds the account ME."""
    app.accounts = [dict(ME)]
    return Auth(make_config(tmp_path))
