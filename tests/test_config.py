"""Tests for mstodo_mcp.config."""

import dataclasses
import json
import sys
from pathlib import Path

import pytest

from mstodo_mcp.config import Config, load_config, save_client_id

GUID = "12345678-90ab-cdef-1234-567890abcdef"
OTHER_GUID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
DEFAULT_AUTHORITY = "https://login.microsoftonline.com/common"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect the user's home directory, as pathlib sees it, to a temporary directory."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return tmp_path


def write_config_file(data_dir: Path, content: str) -> Path:
    path = data_dir / "config.json"
    path.write_text(content, encoding="utf-8")
    return path


def read_config_file(data_dir: Path) -> dict:
    return json.loads((data_dir / "config.json").read_text(encoding="utf-8"))


def test_defaults(tmp_path):
    config = load_config({"MSTODO_DATA_DIR": str(tmp_path)})

    assert config == Config(
        client_id=None,
        authority=DEFAULT_AUTHORITY,
        timezone=None,
        read_only=False,
        allow_plaintext_cache=False,
        data_dir=tmp_path,
    )
    assert config.token_cache_path == tmp_path / "token_cache.bin"
    assert config.ids_path == tmp_path / "ids.sqlite3"


def test_values_from_environment(tmp_path):
    config = load_config(
        {
            "MSTODO_CLIENT_ID": GUID,
            "MSTODO_AUTHORITY": "https://login.microsoftonline.com/consumers",
            "MSTODO_TIMEZONE": "Asia/Hong_Kong",
            "MSTODO_READ_ONLY": "1",
            "MSTODO_ALLOW_PLAINTEXT_CACHE": "true",
            "MSTODO_DATA_DIR": str(tmp_path),
        }
    )

    assert config.client_id == GUID
    assert config.authority == "https://login.microsoftonline.com/consumers"
    assert config.timezone == "Asia/Hong_Kong"
    assert config.read_only is True
    assert config.allow_plaintext_cache is True
    assert config.data_dir == tmp_path


def test_reads_os_environ_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("MSTODO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MSTODO_TIMEZONE", "Europe/Paris")

    config = load_config()

    assert config.data_dir == tmp_path
    assert config.timezone == "Europe/Paris"


@pytest.mark.parametrize("name", ["MSTODO_READ_ONLY", "MSTODO_ALLOW_PLAINTEXT_CACHE"])
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1", True),
        ("true", True),
        ("TRUE", True),
        ("Yes", True),
        (" yes ", True),
        ("on", True),
        ("ON", True),
        ("0", False),
        ("false", False),
        ("False", False),
        ("no", False),
        ("off", False),
        (" OFF ", False),
        ("", False),
        ("   ", False),
    ],
)
def test_boolean_flags(tmp_path, name, raw, expected):
    config = load_config({"MSTODO_DATA_DIR": str(tmp_path), name: raw})

    flag = config.read_only if name == "MSTODO_READ_ONLY" else config.allow_plaintext_cache
    assert flag is expected


@pytest.mark.parametrize("name", ["MSTODO_READ_ONLY", "MSTODO_ALLOW_PLAINTEXT_CACHE"])
@pytest.mark.parametrize("raw", ["maybe", "2", "enabled", "y", "tru", "yes please", "-1"])
def test_unrecognized_boolean_value_is_an_error_not_a_silent_off(tmp_path, name, raw):
    with pytest.raises(ValueError) as caught:
        load_config({"MSTODO_DATA_DIR": str(tmp_path), name: raw})

    message = str(caught.value)
    assert name in message
    assert repr(raw) in message
    assert "1, true, yes or on" in message
    assert "0, false, no or off" in message


def test_blank_values_count_as_unset(tmp_path):
    config = load_config(
        {
            "MSTODO_DATA_DIR": str(tmp_path),
            "MSTODO_CLIENT_ID": " ",
            "MSTODO_AUTHORITY": "",
            "MSTODO_TIMEZONE": "",
        }
    )

    assert config.client_id is None
    assert config.authority == DEFAULT_AUTHORITY
    assert config.timezone is None


def test_default_data_dir_on_windows(monkeypatch, home):
    monkeypatch.setattr(sys, "platform", "win32")
    local = home / "Custom" / "Local"

    assert load_config({"LOCALAPPDATA": str(local)}).data_dir == local / "mstodo-mcp"
    assert load_config({}).data_dir == home / "AppData" / "Local" / "mstodo-mcp"


def test_default_data_dir_on_macos(monkeypatch, home):
    monkeypatch.setattr(sys, "platform", "darwin")

    config = load_config({"XDG_DATA_HOME": str(home / "xdg"), "LOCALAPPDATA": str(home / "lad")})

    assert config.data_dir == home / "Library" / "Application Support" / "mstodo-mcp"


def test_default_data_dir_on_other_systems(monkeypatch, home):
    monkeypatch.setattr(sys, "platform", "linux")

    assert load_config({}).data_dir == home / ".local" / "share" / "mstodo-mcp"
    assert load_config({"XDG_DATA_HOME": ""}).data_dir == home / ".local" / "share" / "mstodo-mcp"
    assert load_config({"XDG_DATA_HOME": str(home / "xdg")}).data_dir == home / "xdg" / "mstodo-mcp"


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_data_dir_override_wins_on_every_system(monkeypatch, home, platform):
    monkeypatch.setattr(sys, "platform", platform)
    env = {
        "MSTODO_DATA_DIR": str(home / "override"),
        "LOCALAPPDATA": str(home / "lad"),
        "XDG_DATA_HOME": str(home / "xdg"),
    }

    assert load_config(env).data_dir == home / "override"


def test_data_dir_override_expands_user(home):
    assert load_config({"MSTODO_DATA_DIR": "~/todo-data"}).data_dir == home / "todo-data"


def test_client_id_from_config_file(tmp_path):
    write_config_file(tmp_path, json.dumps({"client_id": GUID}))

    assert load_config({"MSTODO_DATA_DIR": str(tmp_path)}).client_id == GUID


def test_environment_client_id_beats_config_file(tmp_path):
    write_config_file(tmp_path, json.dumps({"client_id": GUID}))

    config = load_config({"MSTODO_DATA_DIR": str(tmp_path), "MSTODO_CLIENT_ID": OTHER_GUID})

    assert config.client_id == OTHER_GUID


def test_save_client_id_creates_directory_and_file(tmp_path):
    data_dir = tmp_path / "nested" / "mstodo-mcp"

    save_client_id(data_dir, GUID)

    assert read_config_file(data_dir) == {"client_id": GUID}
    assert load_config({"MSTODO_DATA_DIR": str(data_dir)}).client_id == GUID


def test_save_client_id_keeps_other_keys(tmp_path):
    write_config_file(tmp_path, json.dumps({"client_id": OTHER_GUID, "note": "keep me"}))

    save_client_id(tmp_path, GUID.upper())

    assert read_config_file(tmp_path) == {"client_id": GUID.upper(), "note": "keep me"}


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "not-a-guid",
        GUID[:-1],
        GUID + "0",
        GUID + "\n",
        GUID.replace("-", ""),
        "{" + GUID + "}",
        GUID.replace("a", "g"),
    ],
)
def test_save_client_id_rejects_anything_but_a_guid(tmp_path, bad):
    data_dir = tmp_path / "data"

    with pytest.raises(ValueError, match=r"Application \(client\) ID"):
        save_client_id(data_dir, bad)

    assert not data_dir.exists()


@pytest.mark.parametrize("content", ["{not json", "[1, 2]"])
def test_broken_config_file_is_reported_and_left_alone(tmp_path, content):
    path = write_config_file(tmp_path, content)

    with pytest.raises(ValueError, match="config.json"):
        load_config({"MSTODO_DATA_DIR": str(tmp_path)})
    with pytest.raises(ValueError, match="config.json"):
        save_client_id(tmp_path, GUID)

    assert path.read_text(encoding="utf-8") == content


def test_config_is_immutable(tmp_path):
    config = load_config({"MSTODO_DATA_DIR": str(tmp_path)})

    with pytest.raises(dataclasses.FrozenInstanceError):
        config.read_only = True
