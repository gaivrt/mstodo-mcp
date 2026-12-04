"""Tests for mstodo_mcp.cli."""

import json
import os
import sqlite3
import sys
import types
from pathlib import Path

import pytest

from mstodo_mcp import cli
from mstodo_mcp.auth import AuthError

GUID = "12345678-90ab-cdef-1234-567890abcdef"
OTHER_GUID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
DEVICE_PROMPT = "Open https://microsoft.com/devicelogin and enter the code ABCD"


class FakeAuth:
    """Stand-in for the Auth class: scripted results, recorded calls."""

    def __init__(self) -> None:
        self.config = None
        self.calls: list[str] = []
        self.user: str | None = "me@example.com"
        self.error: BaseException | None = None

    def __call__(self, config) -> "FakeAuth":
        """Called in place of the Auth class."""
        self.config = config
        return self

    def _record(self, name: str) -> None:
        self.calls.append(name)
        if self.error:
            raise self.error

    def login_interactive(self, timeout: int = 180) -> str | None:
        self._record("login_interactive")
        return self.user

    def login_device(self, show) -> str | None:
        self._record("login_device")
        show(DEVICE_PROMPT)
        return self.user

    def logout(self) -> bool:
        self._record("logout")
        return self.user is not None

    def username(self) -> str | None:
        self._record("username")
        return self.user


@pytest.fixture(autouse=True)
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Give every test an empty data directory and no other MSTODO_* settings."""
    for name in [name for name in os.environ if name.startswith("MSTODO_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("MSTODO_DATA_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def auth(monkeypatch: pytest.MonkeyPatch) -> FakeAuth:
    fake = FakeAuth()
    monkeypatch.setattr(cli, "Auth", fake)
    return fake


def saved_config(data_dir: Path) -> dict:
    return json.loads((data_dir / "config.json").read_text(encoding="utf-8"))


def test_parser_accepts_every_command():
    parse = cli.build_parser().parse_args

    assert parse([]).command is None
    assert parse(["serve"]).command == "serve"
    assert vars(parse(["login"])) == {"command": "login", "client_id": None, "device": False}
    assert vars(parse(["login", "--client-id", GUID, "--device"])) == {
        "command": "login",
        "client_id": GUID,
        "device": True,
    }
    assert parse(["logout"]).command == "logout"
    assert parse(["status"]).command == "status"


@pytest.mark.parametrize(
    "argv",
    [["frobnicate"], ["login", "--bogus"], ["login", "--client-id"], ["status", "extra"]],
)
def test_bad_arguments_exit_with_usage_on_stderr(argv, capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(argv)

    assert exit_info.value.code == 2
    captured = capsys.readouterr()
    assert "usage:" in captured.err
    assert captured.out == ""


@pytest.mark.parametrize("argv", [[], ["serve"]])
def test_serve_is_the_default_command(argv, monkeypatch):
    ran = []
    server = types.ModuleType("mstodo_mcp.server")
    server.local_server = lambda: "the server of this machine"
    server.run = ran.append
    monkeypatch.setitem(sys.modules, "mstodo_mcp.server", server)

    assert cli.main(argv) == 0
    assert ran == ["the server of this machine"]


@pytest.mark.parametrize(
    ("setting", "value"), [("MSTODO_READ_ONLY", "maybe"), ("MSTODO_TIMEZONE", "Mars/Olympus")]
)
def test_serve_reports_a_bad_setting_without_a_traceback(setting, value, monkeypatch, capsys):
    monkeypatch.setenv(setting, value)
    monkeypatch.setattr("mstodo_mcp.server.run", lambda server: pytest.fail("must not serve"))

    assert cli.main(["serve"]) == 1

    captured = capsys.readouterr()
    assert captured.err.startswith("error: ")
    assert captured.err.count("\n") == 1  # one line, as for the other commands
    assert setting in captured.err
    assert captured.out == ""


def test_serve_reports_a_broken_config_file_without_a_traceback(data_dir, monkeypatch, capsys):
    (data_dir / "config.json").write_text("{not json", encoding="utf-8")
    monkeypatch.setattr("mstodo_mcp.server.run", lambda server: pytest.fail("must not serve"))

    assert cli.main([]) == 1

    captured = capsys.readouterr()
    assert captured.err.startswith("error: ")
    assert "config.json" in captured.err
    assert captured.out == ""


def test_serve_reports_a_corrupt_ids_file_without_a_traceback(data_dir, monkeypatch, capsys):
    (data_dir / "ids.sqlite3").write_bytes(b"not a database at all " * 100)
    monkeypatch.setattr("mstodo_mcp.server.run", lambda server: pytest.fail("must not serve"))

    assert cli.main(["serve"]) == 1

    captured = capsys.readouterr()
    assert captured.err.startswith("error: ")
    assert captured.err.count("\n") == 1
    assert str(data_dir / "ids.sqlite3") in captured.err
    assert "file is not a database" in captured.err
    assert captured.out == ""


def test_serve_reports_a_locked_ids_file_without_a_traceback(data_dir, monkeypatch, capsys):
    monkeypatch.setattr("mstodo_mcp.ids._BUSY_TIMEOUT_SECONDS", 0.05)  # not the ten seconds
    monkeypatch.setattr("mstodo_mcp.server.run", lambda server: pytest.fail("must not serve"))
    holder = sqlite3.connect(data_dir / "ids.sqlite3", isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")  # as a program that is writing to the file holds it
    try:
        assert cli.main([]) == 1
    finally:
        holder.close()

    captured = capsys.readouterr()
    assert captured.err.startswith("error: ")
    assert captured.err.count("\n") == 1
    assert str(data_dir / "ids.sqlite3") in captured.err
    assert "database is locked" in captured.err
    assert captured.out == ""


def test_a_crash_while_serving_keeps_its_traceback(monkeypatch):
    def crash(server) -> None:
        raise ValueError("lost the pipe")

    monkeypatch.setattr("mstodo_mcp.server.run", crash)

    with pytest.raises(ValueError, match="lost the pipe"):  # not turned into an "error:" line
        cli.main(["serve"])


def test_login_uses_the_browser_and_reports_the_account(auth, data_dir, capsys):
    assert cli.main(["login"]) == 0

    assert auth.calls == ["login_interactive"]
    assert capsys.readouterr().out.splitlines()[-1] == "Signed in as me@example.com"
    assert not (data_dir / "config.json").exists()


def test_login_with_client_id_saves_it_first(auth, data_dir):
    assert cli.main(["login", "--client-id", GUID]) == 0

    assert saved_config(data_dir) == {"client_id": GUID}
    assert auth.config.client_id == GUID
    assert auth.calls == ["login_interactive"]


def test_login_client_id_argument_beats_the_environment(auth, data_dir, monkeypatch):
    monkeypatch.setenv("MSTODO_CLIENT_ID", OTHER_GUID)

    assert cli.main(["login", "--client-id", GUID]) == 0

    assert saved_config(data_dir) == {"client_id": GUID}
    assert auth.config.client_id == GUID


def test_login_rejects_a_malformed_client_id(auth, data_dir, capsys):
    assert cli.main(["login", "--client-id", "not-a-guid"]) == 1

    captured = capsys.readouterr()
    assert captured.err.startswith("error: ")
    assert "Application (client) ID" in captured.err
    assert "Traceback" not in captured.err
    assert captured.out == ""
    assert auth.calls == []
    assert not (data_dir / "config.json").exists()


def test_login_with_device_code_prints_the_prompt(auth, capsys):
    assert cli.main(["login", "--device"]) == 0

    assert auth.calls == ["login_device"]
    assert capsys.readouterr().out.splitlines() == [
        DEVICE_PROMPT,
        "Signed in as me@example.com",
    ]


def test_login_failure_goes_to_stderr_with_a_nonzero_exit(auth, capsys):
    auth.error = AuthError("Sign-in failed: AADSTS65004: User declined to consent.")

    assert cli.main(["login"]) == 1

    captured = capsys.readouterr()
    assert captured.err == "error: Sign-in failed: AADSTS65004: User declined to consent.\n"
    assert "Signed in" not in captured.out


def test_ctrl_c_during_login_is_not_a_traceback(auth, capsys):
    auth.error = KeyboardInterrupt()

    assert cli.main(["login"]) == 130

    assert capsys.readouterr().err == "Cancelled.\n"


def test_logout(auth, capsys):
    assert cli.main(["logout"]) == 0
    assert capsys.readouterr().out == "Signed out.\n"

    auth.user = None
    assert cli.main(["logout"]) == 0
    assert capsys.readouterr().out == "No account was signed in.\n"


def test_status_when_nothing_is_configured(data_dir, capsys):
    # The real Auth: without a client ID it reports "signed out" without any I/O.
    assert cli.main(["status"]) == 0

    assert capsys.readouterr().out.splitlines() == [
        "Client ID: not configured (run `mstodo-mcp login --client-id <ID>`)",
        f"Data dir:  {data_dir}",
        "Timezone:  system default",
        "Read-only: no",
        "Account:   not signed in",
    ]
    assert list(data_dir.iterdir()) == []


def test_status_when_signed_in_and_configured(auth, data_dir, monkeypatch, capsys):
    monkeypatch.setenv("MSTODO_CLIENT_ID", GUID)
    monkeypatch.setenv("MSTODO_TIMEZONE", "Asia/Hong_Kong")
    monkeypatch.setenv("MSTODO_READ_ONLY", "yes")

    assert cli.main(["status"]) == 0

    assert capsys.readouterr().out.splitlines() == [
        f"Client ID: {GUID}",
        f"Data dir:  {data_dir}",
        "Timezone:  Asia/Hong_Kong",
        "Read-only: yes",
        "Account:   me@example.com",
    ]
    assert auth.config.read_only is True


def test_status_shows_the_configuration_even_when_the_account_lookup_fails(auth, data_dir, capsys):
    auth.error = AuthError("Setting up sign-in failed: ConnectionError: offline")

    assert cli.main(["status"]) == 1

    captured = capsys.readouterr()
    assert captured.err == "error: Setting up sign-in failed: ConnectionError: offline\n"
    assert captured.out.splitlines() == [
        "Client ID: not configured (run `mstodo-mcp login --client-id <ID>`)",
        f"Data dir:  {data_dir}",
        "Timezone:  system default",
        "Read-only: no",
    ]


def test_broken_config_file_is_reported_without_a_traceback(auth, data_dir, capsys):
    (data_dir / "config.json").write_text("{not json", encoding="utf-8")

    assert cli.main(["status"]) == 1

    captured = capsys.readouterr()
    assert captured.err.startswith("error: ")
    assert "config.json" in captured.err
    assert "Traceback" not in captured.err
    assert captured.out == ""
