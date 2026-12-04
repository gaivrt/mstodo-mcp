"""Settings read from MSTODO_* environment variables.

The client ID can also be stored in config.json inside the data directory (it is a public
application identifier, not a secret); the environment variable takes precedence.
"""

import json
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

DEFAULT_AUTHORITY = "https://login.microsoftonline.com/common"
_APP_DIR = "mstodo-mcp"
_CONFIG_FILE = "config.json"
_GUID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"", "0", "false", "no", "off"}  # unset or blank counts as off


@dataclass(frozen=True)
class Config:
    client_id: str | None
    authority: str
    timezone: str | None
    read_only: bool
    allow_plaintext_cache: bool
    data_dir: Path

    @property
    def token_cache_path(self) -> Path:
        return self.data_dir / "token_cache.bin"

    @property
    def ids_path(self) -> Path:
        return self.data_dir / "ids.sqlite3"


def load_config(env: Mapping[str, str] | None = None) -> Config:
    """Build the configuration from ``env`` (default: the process environment)."""
    if env is None:
        env = os.environ
    data_dir = _data_dir(env)
    return Config(
        client_id=_text(env, "MSTODO_CLIENT_ID") or _read_saved(data_dir).get("client_id") or None,
        authority=_text(env, "MSTODO_AUTHORITY") or DEFAULT_AUTHORITY,
        timezone=_text(env, "MSTODO_TIMEZONE"),
        read_only=_flag(env, "MSTODO_READ_ONLY"),
        allow_plaintext_cache=_flag(env, "MSTODO_ALLOW_PLAINTEXT_CACHE"),
        data_dir=data_dir,
    )


def save_client_id(data_dir: Path, client_id: str) -> None:
    """Store the client ID in ``data_dir``/config.json, keeping any other keys in the file."""
    if not _GUID.fullmatch(client_id):
        raise ValueError(
            f"{client_id!r} is not a valid client ID. Expected a GUID such as "
            "00000000-0000-0000-0000-000000000000: copy the 'Application (client) ID' "
            "from the Overview page of your app registration in the Azure portal."
        )
    saved = _read_saved(data_dir)
    saved["client_id"] = client_id
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / _CONFIG_FILE).write_text(json.dumps(saved, indent=2) + "\n", encoding="utf-8")


def _read_saved(data_dir: Path) -> dict:
    """Contents of config.json, or an empty dict when the file does not exist."""
    path = data_dir / _CONFIG_FILE
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        raise ValueError(f"{path} is not valid JSON ({exc}). Fix or delete the file.") from exc
    if not isinstance(saved, dict):
        raise ValueError(f"{path} must contain a JSON object. Fix or delete the file.")
    return saved


def _text(env: Mapping[str, str], name: str) -> str | None:
    """Value of a variable, treating a blank value as unset."""
    return env.get(name, "").strip() or None


def _flag(env: Mapping[str, str], name: str) -> bool:
    """Boolean variable; a value that is neither on nor off is an error, never a silent off."""
    value = env.get(name, "").strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ValueError(
        f"{name} is set to {env[name]!r}, which is not a boolean. Use 1, true, yes or on "
        "to enable it, or 0, false, no or off (or leave it unset) to disable it."
    )


def _data_dir(env: Mapping[str, str]) -> Path:
    override = _text(env, "MSTODO_DATA_DIR")
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = _text(env, "LOCALAPPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        base = _text(env, "XDG_DATA_HOME")
        root = Path(base) if base else Path.home() / ".local" / "share"
    return root / _APP_DIR
