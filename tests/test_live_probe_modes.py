"""The live probe's small modes and its command line: --cleanup, --inspect and main()."""

import asyncio
import signal
import types

import httpx
import live_probe
import pytest
from fake_graph import FakeGraph
from fake_helpers import (
    BASE,
    api_fixture,  # noqa: F401
    fake_fixture,  # noqa: F401
)
from probe_modes import cleanup, inspect
from probe_report import pretty
from test_live_probe import OWNED, list_names, seed, snapshot
from test_live_probe_failures import Flaky, client

pytestmark = pytest.mark.anyio

LEFTOVERS = ["mstodo-mcp probe 2026-12-01 10:00:00", "mstodo-mcp probe 2026-12-02 09:00:00 renamed"]
LOOKALIKES = [
    "mstodo-mcp probes",
    "mstodo-mcp probe",  # without the space that ends the prefix
    "MSTODO-MCP PROBE 2026-12-01 10:00:00",
    " mstodo-mcp probe 2026-12-01 10:00:00",
    "PRIVATE-LIST-NAME",
]
NOT_SIGNED_IN = "Not signed in. Run: uv run mstodo-mcp login"


def seed_leftovers(fake: FakeGraph) -> None:
    """Two probe lists that crashed runs left, between lists that only look similar."""
    for name in (LOOKALIKES[0], LEFTOVERS[0], *LOOKALIKES[1:], LEFTOVERS[1]):
        fake.add_task(fake.add_list(name), f"task in {name}")


@pytest.mark.parametrize("partial", [None, 1])
async def test_cleanup_deletes_exactly_the_lists_with_the_prefix(fake, api, partial):
    seed_leftovers(fake)
    fake.partial_lists = partial  # the plain listing may show less than delta does
    told: list[str] = []
    assert await cleanup(api, told.append)
    assert told == [f"Deleted: {name}" for name in LEFTOVERS]
    writes = [record.method for record in fake.requests if record.method != "GET"]
    assert writes == ["DELETE", "DELETE"]
    fake.partial_lists = None
    assert await list_names(fake) == sorted(LOOKALIKES)
    for name in LOOKALIKES:
        tasks = fake.tasks_in(fake.list_named(name)["id"])
        assert [task["title"] for task in tasks] == [f"task in {name}"]


async def test_cleanup_says_so_when_nothing_is_left_over(fake, api):
    seed(fake)
    before = snapshot(fake)
    told: list[str] = []
    assert await cleanup(api, told.append)
    assert told == ["No leftover probe lists: no list name starts with 'mstodo-mcp probe '."]
    assert {record.method for record in fake.requests} == {"GET"}
    assert snapshot(fake) == before


async def test_cleanup_tells_which_list_it_could_not_delete(fake):
    seed_leftovers(fake)
    error = {"error": {"code": "generalException", "message": "Try again later."}}
    deletions: list[int] = []

    def hook(request: httpx.Request, number: int) -> httpx.Response | None:
        if request.method != "DELETE":
            return None
        deletions.append(number)
        return httpx.Response(500, json=error) if len(deletions) == 1 else None

    told: list[str] = []
    async with client(fake, hook) as api:
        assert not await cleanup(api, told.append)
    assert told == [
        f"Could NOT delete: {LEFTOVERS[0]} (500 generalException)",
        f"Deleted: {LEFTOVERS[1]}",
    ]
    assert await list_names(fake) == sorted([*LOOKALIKES, LEFTOVERS[0]])


async def test_cleanup_stops_at_a_network_failure(fake):
    seed_leftovers(fake)

    def hook(request: httpx.Request, number: int) -> None:
        raise httpx.ConnectError("connection lost", request=request)

    told: list[str] = []
    async with client(fake, hook) as api:
        assert not await cleanup(api, told.append)
    assert told == ["Network failure, stopped: ConnectError: connection lost"]
    assert fake.requests == []


async def test_inspect_prints_the_raw_json_of_every_task_with_that_title(fake, api):
    first, second, *_ = seed(fake)
    note = {"content": "2 litres", "contentType": "text"}
    milk = fake.add_task(first, "Buy Milk", body=note)
    fake.add_step(first, milk, "whole milk", checked=True)
    fake.add_link(first, milk, url="https://example.com/milk", name="Offer")
    bought = fake.add_task(second, "BUY MILK", status="completed")
    fake.add_task(first, "Buy milk tomorrow")
    before = snapshot(fake)

    told: list[str] = []
    assert await inspect(api, "  buy milk ", told.append)
    assert {record.method for record in fake.requests} == {"GET"}  # no write at all
    assert snapshot(fake) == before

    path = f"/me/todo/lists/{first}/tasks/{milk}"
    steps = (await api.get(f"{path}/checklistItems")).json()["value"]
    links = (await api.get(f"{path}/linkedResources")).json()["value"]
    assert steps[0]["displayName"] == "whole milk"
    assert links[0]["webUrl"] == "https://example.com/milk"
    assert told == [
        f"== Match 1, in the list: {OWNED[0]} ==",
        pretty((await api.get(path)).json()),
        "checklistItems:",
        pretty(steps),
        "linkedResources:",
        pretty(links),
        "",
        f"== Match 2, in the list: {OWNED[1]} ==",
        pretty((await api.get(f"/me/todo/lists/{second}/tasks/{bought}")).json()),
        "checklistItems:",
        "[]",
        "linkedResources:",
        "[]",
        "",
        "2 task(s) titled 'buy milk'; searched 5 tasks in 2 lists.",
    ]
    assert '"content": "2 litres"' in told[1] and f'"id": "{milk}"' in told[1]  # raw: whole ids


@pytest.mark.parametrize("top_rejected", [False, True])
async def test_inspect_reads_every_page_and_the_lists_only_delta_shows(fake, top_rejected):
    big = fake.add_list("Big")
    for number in range(120):
        fake.add_task(big, f"filler {number}")
    fake.add_task(big, "needle")
    fake.add_task(fake.add_list("Hidden"), "Needle")
    fake.partial_lists = 1  # the plain listing shows the first list only
    refusal = {"error": {"code": "BadRequest", "message": "$top is not supported."}}

    def hook(request: httpx.Request, number: int) -> httpx.Response | None:
        rejected = top_rejected and "$top" in request.url.params
        return httpx.Response(400, json=refusal) if rejected else None

    told: list[str] = []
    async with client(fake, hook) as api:
        assert await inspect(api, "needle", told.append)
    assert [line for line in told if line.startswith("==")] == [
        "== Match 1, in the list: Big ==",
        "== Match 2, in the list: Hidden ==",
    ]
    assert told[-1] == "2 task(s) titled 'needle'; searched 122 tasks in 2 lists."
    assert {record.method for record in fake.requests} == {"GET"}


async def test_inspect_says_when_no_task_has_that_title(fake, api):
    seed(fake)
    told: list[str] = []
    assert await inspect(api, "nothing like this", told.append)
    assert told == ["0 task(s) titled 'nothing like this'; searched 2 tasks in 2 lists."]


def wire(monkeypatch, fake, *, read_only=False, signed_in=True, zone="Asia/Shanghai", hook=None):
    """Make main() talk to the fake service; returns what the stand-in for Auth was asked."""
    asked: list[str] = []
    config = types.SimpleNamespace(read_only=read_only, timezone=zone)

    class Auth:
        def __init__(self, given: object) -> None:
            assert given is config
            asked.append("Auth")

        def token(self, force_refresh: bool = False) -> str:
            asked.append(f"token(force_refresh={force_refresh})")
            if not signed_in:
                raise live_probe.AuthError(NOT_SIGNED_IN)
            return fake.get_token(force_refresh)

    def make_client(token: str) -> httpx.AsyncClient:
        transport = Flaky(fake, hook) if hook else fake.transport
        headers = {"Authorization": f"Bearer {token}"}
        return httpx.AsyncClient(transport=transport, base_url=BASE, headers=headers)

    monkeypatch.setattr(live_probe, "load_config", lambda: config)
    monkeypatch.setattr(live_probe, "Auth", Auth)
    monkeypatch.setattr(live_probe, "make_client", make_client)
    return asked


def test_main_runs_the_probe_with_a_fresh_token_and_exits_with_0(fake, monkeypatch, capsys):
    seed(fake)
    before = snapshot(fake)
    asked = wire(monkeypatch, fake)
    assert live_probe.main([]) == 0
    output = capsys.readouterr().out
    assert output.startswith("mstodo-mcp live probe report\n")
    assert "Time zone:  Asia/Shanghai (IANA name), China Standard Time (Windows name)\n" in output
    assert "== A. List enumeration ==" in output and "== N. The list itself ==" in output
    assert output.endswith("Run completed: yes\nTemporary list deleted: yes\n")
    assert "PRIVATE" not in output
    assert asked == ["Auth", "token(force_refresh=True)"]
    assert asyncio.run(list_names(fake)) == sorted(OWNED)
    assert snapshot(fake) == before


@pytest.mark.parametrize("argv", [[], ["--cleanup"]])
def test_read_only_refuses_the_writing_modes_before_any_request(fake, monkeypatch, capsys, argv):
    fake.add_list(LEFTOVERS[0])
    asked = wire(monkeypatch, fake, read_only=True)
    assert live_probe.main(argv) == 1
    output = capsys.readouterr().out
    assert output.startswith("Refused: MSTODO_READ_ONLY is set, so the access token has no write")
    assert asked == []  # not even a token was asked for
    assert fake.requests == []


def test_read_only_leaves_inspect_usable(fake, monkeypatch, capsys):
    seed(fake)
    wire(monkeypatch, fake, read_only=True)
    assert live_probe.main(["--inspect", "private-task-title"]) == 0
    output = capsys.readouterr().out
    assert output.startswith("== Match 1, in the list: PRIVATE-LIST-NAME ==\n{\n")
    assert output.endswith("1 task(s) titled 'private-task-title'; searched 2 tasks in 2 lists.\n")
    assert {record.method for record in fake.requests} == {"GET"}


@pytest.mark.parametrize("argv", [[], ["--cleanup"], ["--inspect", "x"]])
def test_without_a_sign_in_main_prints_the_auth_message_and_fails(fake, monkeypatch, capsys, argv):
    asked = wire(monkeypatch, fake, signed_in=False)
    assert live_probe.main(argv) == 1
    assert capsys.readouterr().out == f"{NOT_SIGNED_IN}\n"
    assert asked == ["Auth", "token(force_refresh=True)"]
    assert fake.requests == []


def test_a_configuration_error_is_printed_and_fails(fake, monkeypatch, capsys):
    asked = wire(monkeypatch, fake, zone="Mars/Phobos")  # the real user_zone refuses this one
    assert live_probe.main([]) == 1
    assert "Mars/Phobos" in capsys.readouterr().out

    def broken() -> None:
        raise ValueError("MSTODO_READ_ONLY must be 0 or 1.")

    monkeypatch.setattr(live_probe, "load_config", broken)
    assert live_probe.main([]) == 1
    assert capsys.readouterr().out == "MSTODO_READ_ONLY must be 0 or 1.\n"
    assert asked == [] and fake.requests == []


def test_help_needs_neither_configuration_nor_sign_in(monkeypatch, capsys):
    def unreachable() -> None:
        raise AssertionError("--help must not get this far")

    monkeypatch.setattr(live_probe, "load_config", unreachable)
    with pytest.raises(SystemExit) as stop:
        live_probe.main(["--help"])
    assert stop.value.code == 0
    usage = capsys.readouterr().out
    assert usage.startswith("usage: live_probe.py [-h] [--inspect TITLE | --cleanup]\n")
    assert "read-only" in usage and '"mstodo-mcp probe "' in usage

    with pytest.raises(SystemExit) as stop:
        live_probe.main(["--cleanup", "--inspect", "x"])  # one mode at a time
    assert stop.value.code == 2


def test_main_cleanup_deletes_the_leftovers_and_exits_with_0(fake, monkeypatch, capsys):
    seed_leftovers(fake)
    wire(monkeypatch, fake)
    assert live_probe.main(["--cleanup"]) == 0
    assert capsys.readouterr().out == "".join(f"Deleted: {name}\n" for name in LEFTOVERS)
    assert asyncio.run(list_names(fake)) == sorted(LOOKALIKES)


def test_ctrl_c_during_the_run_deletes_the_temp_list_and_exits_with_1(fake, monkeypatch, capsys):
    seed(fake)
    before = snapshot(fake)

    def hook(request: httpx.Request, number: int) -> None:
        if number == 30:
            signal.raise_signal(signal.SIGINT)  # Ctrl+C: asyncio.run cancels the run

    wire(monkeypatch, fake, hook=hook)
    assert live_probe.main([]) == 1
    output = capsys.readouterr().out
    assert "== N. The list itself ==" not in output
    assert output.endswith(
        "Run completed: NO, it was aborted\nTemporary list deleted: yes\n"
        f"Interrupted. Should a probe list be left over:\n{live_probe.HOW_TO_REMOVE}\n"
    )
    assert asyncio.run(list_names(fake)) == sorted(OWNED)
    assert snapshot(fake) == before
