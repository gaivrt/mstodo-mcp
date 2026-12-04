"""Sign-in and access tokens for Microsoft Graph, through an MSAL public client.

Nothing in this module may write to stdout: inside the MCP server, stdout carries the
protocol. MSAL itself reports through ``logging`` and ``warnings`` only.
"""

import base64
import contextlib
import json
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import msal
import msal_extensions

from mstodo_mcp.config import Config

NOT_SIGNED_IN = (
    "Not signed in. Run `mstodo-mcp login` in a terminal, "
    'or call the account tool with action="login".'
)
_HTTP_TIMEOUT = 30  # seconds per request; MSAL would otherwise wait indefinitely
# Token endpoint errors that only a new interactive sign-in can resolve.
_REAUTH_ERRORS = {"invalid_grant", "interaction_required"}


class AuthError(Exception):
    """Sign-in or token acquisition failed; the message says why and what to do."""


class NotSignedIn(AuthError):
    """No usable account: the user has to sign in (again)."""


class Auth:
    """The signed-in Microsoft account and its access tokens.

    Constructing this does no I/O; the MSAL application is created on first use.

    No token is kept here. MSAL serves a still-valid one from its cache, and that cache
    follows its file, so a sign-in or sign-out by another process applies to the next call.
    """

    def __init__(self, config: Config) -> None:
        self._config = config
        self._scopes = ["Tasks.Read" if config.read_only else "Tasks.ReadWrite"]
        self._lock = threading.Lock()
        self._msal_app: msal.PublicClientApplication | None = None

    def login_interactive(self, timeout: int = 180) -> str:
        """Sign in through the system browser and return the username."""
        app = self._app()
        with _failures("Sign-in"):
            # MSAL redirects to a loopback port picked by the system and uses PKCE.
            result = app.acquire_token_interactive(
                self._scopes, prompt=msal.Prompt.SELECT_ACCOUNT, timeout=timeout
            )
        return self._finish_login(app, result)

    def login_device(self, show: Callable[[str], None]) -> str:
        """Sign in with a device code; ``show`` receives the instructions for the user."""
        app = self._app()
        with _failures("Sign-in"):
            flow = app.initiate_device_flow(self._scopes)
            if "user_code" not in flow:
                raise AuthError(f"Could not start device code sign-in: {_describe(flow)}")
            show(flow["message"])
            result = app.acquire_token_by_device_flow(flow)  # blocks until the user is done
        return self._finish_login(app, result)

    def logout(self) -> bool:
        """Remove every cached account; return whether there was one."""
        app = self._app()
        with self._lock, _failures("Sign-out"):
            accounts = app.get_accounts()
            for account in accounts:
                app.remove_account(account)
        return bool(accounts)

    def username(self) -> str | None:
        """Username of the signed-in account, or None when signed out."""
        if not self._config.client_id:
            return None  # nobody can be signed in before a client ID is configured
        app = self._app()
        with _failures("Reading the signed-in account"):
            accounts = app.get_accounts()
        return accounts[0]["username"] if accounts else None

    def token(self, force_refresh: bool = False) -> str:
        """Return a valid access token; safe to call from several threads at once."""
        app = self._app()
        # One caller at a time: a token that is due for renewal is then renewed over the
        # network once, and the callers waiting here get it from MSAL's cache.
        with self._lock, _failures("Getting an access token"):
            accounts = app.get_accounts()
            if not accounts:
                raise NotSignedIn(NOT_SIGNED_IN)
            # MSAL answers from its cache, without the network, while the token is valid
            # for five more minutes and no refresh is forced.
            result = app.acquire_token_silent_with_error(
                self._scopes, accounts[0], force_refresh=force_refresh
            )
        if not result:  # nothing cached for this account and client
            raise NotSignedIn(NOT_SIGNED_IN)
        if "access_token" not in result:
            if result.get("error") in _REAUTH_ERRORS:
                raise NotSignedIn(f"{NOT_SIGNED_IN} ({_describe(result)})")
            raise AuthError(f"Getting an access token failed: {_describe(result)}")
        return result["access_token"]

    def _app(self) -> msal.PublicClientApplication:
        with self._lock:
            if self._msal_app is None:
                self._msal_app = _build_app(self._config)
            return self._msal_app

    def _finish_login(self, app: msal.PublicClientApplication, result: dict) -> str:
        """Check a login result and make its account the only one in the cache."""
        if "access_token" not in result:
            raise AuthError(f"Sign-in failed: {_describe(result)}")
        keep = _home_account_id(result)
        with self._lock, _failures("Sign-in"):
            accounts = app.get_accounts()
            usernames = [a["username"] for a in accounts if a["home_account_id"] == keep]
            if not usernames:  # never drop other accounts without knowing which one to keep
                raise AuthError("Signed in, but the account is missing from the token cache.")
            for account in accounts:
                if account["home_account_id"] != keep:
                    app.remove_account(account)
        return usernames[0]


def _build_app(config: Config) -> msal.PublicClientApplication:
    if not config.client_id:
        raise AuthError(
            "No client ID is configured. Run `mstodo-mcp login --client-id <ID>` "
            "or set the MSTODO_CLIENT_ID environment variable."
        )
    with _failures("Setting up sign-in"):
        # The constructor downloads the authority's OpenID configuration.
        return msal.PublicClientApplication(
            config.client_id,
            authority=config.authority,
            token_cache=_build_cache(config),
            timeout=_HTTP_TIMEOUT,
        )


def _build_cache(config: Config) -> msal_extensions.PersistedTokenCache:
    """Token cache encrypted by the operating system (DPAPI, Keychain or libsecret)."""
    path = config.token_cache_path
    try:
        # A str, not a Path: the Keychain and libsecret backends call .encode() on it.
        persistence = msal_extensions.build_encrypted_persistence(str(path))
    except (ImportError, RuntimeError, ValueError) as exc:
        if not config.allow_plaintext_cache:
            raise AuthError(
                f"Encrypted token storage is not available on this system ({exc}). "
                "On Linux it needs libsecret, PyGObject and an unlocked keyring, see "
                "https://github.com/AzureAD/microsoft-authentication-extensions-for-python"
                "/wiki/Encryption-on-Linux. To keep the tokens unencrypted in a file "
                "instead (mode 0600), set MSTODO_ALLOW_PLAINTEXT_CACHE=1."
            ) from exc
        persistence = _plaintext_persistence(path)
    return msal_extensions.PersistedTokenCache(persistence)


def _plaintext_persistence(path: Path) -> msal_extensions.FilePersistence:
    """Unencrypted token file that only its owner can read (the mode matters on POSIX)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600)
    path.chmod(0o600)  # also tightens a file that already existed
    return msal_extensions.FilePersistence(str(path))


def _home_account_id(result: dict) -> str | None:
    """The key under which MSAL caches the account that a token response belongs to."""
    try:
        raw = result["client_info"]  # base64url JSON without padding
        info = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
        return f"{info['uid']}.{info['utid']}"
    except (KeyError, TypeError, ValueError):
        return None


def _describe(result: dict) -> str:
    """The readable part of an MSAL error response."""
    return result.get("error_description") or result.get("error") or "unknown error"


@contextlib.contextmanager
def _failures(action: str) -> Iterator[None]:
    """Turn whatever MSAL, its HTTP client or the keyring backend raise into AuthError."""
    try:
        yield
    except AuthError:
        raise
    except Exception as exc:
        raise AuthError(f"{action} failed: {type(exc).__name__}: {exc}") from exc
