"""The live probe when things go wrong: the network, the cleanup, an experiment, the answers."""

import asyncio
from collections.abc import Callable
from pathlib import Path

import httpx
import live_probe
import probe_exp_dates
import pytest
from fake_graph import FakeGraph
from fake_helpers import (
    BASE,
    NOW,
    api_fixture,  # noqa: F401
    fake_fixture,  # noqa: F401
)
from probe_modes import cleanup
from test_live_probe import OWNED, TEMP_NAME, ZONE, list_names, run, seed, snapshot

pytestmark = pytest.mark.anyio

Hook = Callable[[httpx.Request, int], httpx.Response | None]
LOST = "ABORTED: network failure: ConnectError: connection lost"
HERE = "test_live_probe_failures.py:"  # where the failures of this file are raised
HOW_TO_REMOVE = "Remove it in the To Do app, or run: uv run python scripts/live_probe.py --cleanup"
UNFINISHED = f'The creating request did not finish. Should a list named "{TEMP_NAME}" exist anyway:'
NOTHING = "Temporary list deleted: nothing to delete (its creation did not succeed)"


class Flaky(httpx.AsyncBaseTransport):
    """The fake service behind a hook, which may fail a request or answer it in its place."""

    def __init__(self, fake: FakeGraph, hook: Hook) -> None:
        self.fake, self.hook, self.count = fake, hook, 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        number, self.count = self.count, self.count + 1  # requests are numbered from 0
        answer = self.hook(request, number)
        if answer is not None:
            return answer
        return await self.fake.transport.handle_async_request(request)


def client(fake: FakeGraph, hook: Hook = lambda request, number: None) -> httpx.AsyncClient:
    headers = {"Authorization": f"Bearer {fake.get_token()}"}
    return httpx.AsyncClient(transport=Flaky(fake, hook), base_url=BASE, headers=headers)


def on_the_list(request: httpx.Request) -> bool:
    """Whether a request addresses a list itself: /v1.0/me/todo/lists/{list}."""
    path = request.url.path
    return path.count("/") == 5 and not path.endswith("/delta")


def lost(request: httpx.Request) -> httpx.ConnectError:
    return httpx.ConnectError("connection lost", request=request)


@pytest.mark.parametrize("failing", [5, 40, 100])
async def test_a_network_failure_aborts_the_run_and_the_temp_list_is_still_deleted(fake, failing):
    seed(fake)
    before = snapshot(fake)

    def hook(request: httpx.Request, number: int) -> None:
        if number == failing:  # number 5 is one of four creations that are in flight together
            raise lost(request)

    async with client(fake, hook) as api:
        ok, report, _ = await run(api)
    assert not ok
    assert LOST in report
    assert "== B. Paging and throttling ==" in report
    assert "== N. The list itself ==" not in report  # nothing ran after the failure
    assert report.endswith("Run completed: NO, it was aborted\nTemporary list deleted: yes")
    assert await list_names(fake) == sorted(OWNED)
    assert snapshot(fake) == before


async def test_when_the_network_stays_down_the_report_tells_how_to_remove_the_list(fake):
    def hook(request: httpx.Request, number: int) -> None:
        if number >= 20:
            raise lost(request)

    async with client(fake, hook) as api:
        ok, report, _ = await run(api)
    assert not ok
    assert LOST in report
    assert f"  !! ConnectError: connection lost at {HERE}" in report  # the cleanup's own failure
    assert report.endswith(
        f'Temporary list deleted: NO. It is named "{TEMP_NAME}".\n{HOW_TO_REMOVE}'
    )
    assert await list_names(fake) == [TEMP_NAME]


async def test_when_the_creating_request_fails_the_report_names_the_list(fake):
    def hook(request: httpx.Request, number: int) -> None:
        raise lost(request)

    async with client(fake, hook) as api:
        ok, report, _ = await run(api)
    assert not ok
    assert f"{UNFINISHED}\n{HOW_TO_REMOVE}\n\n{LOST}\n" in report
    assert "== A. List enumeration ==" not in report
    assert report.endswith(f"Run completed: NO, it was aborted\n{NOTHING}")
    assert fake.requests == []


async def test_a_rejected_creation_ends_the_run_before_any_experiment(fake):
    refusal = {"error": {"code": "Forbidden", "message": "No write permission."}}
    numbers: list[int] = []

    def hook(request: httpx.Request, number: int) -> httpx.Response:
        numbers.append(number)
        return httpx.Response(403, json=refusal)

    async with client(fake, hook) as api:
        ok, report, _ = await run(api)
    assert not ok
    assert "  -> 403 Forbidden: No write permission.\n" in report
    assert "ABORTED: the temporary list could not be created (403 Forbidden)\n" in report
    assert "== A. List enumeration ==" not in report
    assert report.endswith(f"Run completed: NO, it was aborted\n{NOTHING}")
    assert numbers == [0]


async def test_a_failing_final_delete_names_the_list_and_how_to_remove_it(fake):
    seed(fake)
    error = {"error": {"code": "generalException", "message": "Try again later."}}

    def hook(request: httpx.Request, number: int) -> httpx.Response | None:
        failing = request.method == "DELETE" and on_the_list(request)
        return httpx.Response(500, json=error) if failing else None

    async with client(fake, hook) as api:
        ok, report, _ = await run(api)
    left = f"{TEMP_NAME} renamed"  # experiment N has renamed the list by then
    assert ok  # the experiments ran; what is left over is said loudly instead
    assert (
        "=> DELETE of a list that still contains tasks: 500 generalException; "
        "GET of the list afterwards: 200\n"
    ) in report
    assert report.endswith(f'Temporary list deleted: NO. It is named "{left}".\n{HOW_TO_REMOVE}')
    assert await list_names(fake) == sorted([*OWNED, left])

    told: list[str] = []
    async with client(fake) as api:
        assert await cleanup(api, told.append)
    assert told == [f"Deleted: {left}"]
    assert await list_names(fake) == sorted(OWNED)


async def test_a_final_delete_that_cannot_be_sent_is_reported_the_same_way(fake):
    def hook(request: httpx.Request, number: int) -> None:
        if request.method == "DELETE" and on_the_list(request):
            raise httpx.ReadTimeout("timed out", request=request)

    async with client(fake, hook) as api:
        ok, report, _ = await run(api)
    assert ok
    assert f"  !! ReadTimeout: timed out at {HERE}" in report
    assert report.endswith(
        f'Temporary list deleted: NO. It is named "{TEMP_NAME} renamed".\n{HOW_TO_REMOVE}'
    )


async def test_an_expired_token_leaves_the_list_and_the_report_says_so(fake):
    def hook(request: httpx.Request, number: int) -> None:
        if number == 50:
            fake.expire_token()

    async with client(fake, hook) as api:
        ok, report, _ = await run(api)
    assert ok  # every later request is answered 401, which each section records
    assert "rejected (401 InvalidAuthenticationToken)" in report
    assert report.endswith(
        f'Temporary list deleted: NO. It is named "{TEMP_NAME}".\n{HOW_TO_REMOVE}'
    )


async def test_an_experiment_that_raises_does_not_stop_the_following_ones(fake, api, monkeypatch):
    async def broken(s) -> None:
        await s.create({"title": "before the failure"})
        raise RuntimeError("evaluation went wrong")

    experiments = [
        (letter, title, broken if letter == "D" else experiment)
        for letter, title, experiment in live_probe.EXPERIMENTS
    ]
    monkeypatch.setattr(live_probe, "EXPERIMENTS", experiments)
    seed(fake)
    ok, report, _ = await run(api)
    assert ok
    stopped = f"=> the experiment stopped early: RuntimeError: evaluation went wrong at {HERE}"
    section = report.split("== D. Due dates ==")[1].split("== E. Reminders ==")[0]
    assert '  body: {"title":"before the failure"}\n  -> 201' in section
    assert stopped in section
    for letter, title, _ in experiments[4:]:
        assert f"== {letter}. {title} ==" in report
    assert "=> PATCH isReminderOn false: isReminderOn true" in report  # the last step of E
    assert "=> renaming a list: 200; name as written: yes" in report  # N
    summary = report.split("== Summary ==")[1]
    assert f"\nD. Due dates\n  {stopped}" in summary
    assert summary.endswith("Run completed: yes\nTemporary list deleted: yes")
    assert await list_names(fake) == sorted(OWNED)


async def test_a_step_that_fails_while_evaluating_does_not_stop_the_next_steps(
    fake, api, monkeypatch
):
    original, calls = probe_exp_dates.explain, []

    def explode(returned: object, written: dict, s) -> str:
        calls.append(written)
        if len(calls) == 1:
            raise ZeroDivisionError("bad arithmetic")
        return original(returned, written, s)

    monkeypatch.setattr(probe_exp_dates, "explain", explode)
    ok, report, _ = await run(api)
    assert ok
    failed = "(1) dueDateTime T00:00:00 in the user zone: the probe failed here: ZeroDivisionError"
    assert f"=> {failed}: bad arithmetic at {HERE}" in report
    section = report.split("== D. Due dates ==")[1].split("== E. Reminders ==")[0]
    assert "(2) dueDateTime T00:00:00 with the IANA name as timeZone\n" in section
    assert "(8) dueDateTime time zone Not/AZone\n" in section
    assert "=> a non-midnight time (15:30, user zone) is cut to midnight" in section
    assert len(calls) > 8
    assert f"\nD. Due dates\n  => {failed}" in report.split("== Summary ==")[1]
    assert report.endswith("Run completed: yes\nTemporary list deleted: yes")


@pytest.mark.parametrize("at", [0, 30])
async def test_a_run_cancelled_as_ctrl_c_cancels_it_still_cleans_up(fake, at):
    seed(fake)
    before = snapshot(fake)
    lines: list[str] = []
    running: list[asyncio.Task] = []

    def hook(request: httpx.Request, number: int) -> None:
        if number == at:
            running[0].cancel()  # what asyncio.run does to the main task on Ctrl+C

    async with client(fake, hook) as api:
        running.append(asyncio.ensure_future(live_probe.run_probe(api, ZONE, NOW, lines.append)))
        with pytest.raises(asyncio.CancelledError):
            await running[0]
    report = "\n".join(lines)
    assert "== N. The list itself ==" not in report
    if at:
        assert report.endswith("Run completed: NO, it was aborted\nTemporary list deleted: yes")
    else:  # during the creating request: whether the list exists is not known
        assert f"{UNFINISHED}\n{HOW_TO_REMOVE}\n" in report
        assert report.endswith(f"Run completed: NO, it was aborted\n{NOTHING}")
    assert await list_names(fake) == sorted(OWNED)
    assert snapshot(fake) == before


FOREIGN = "https://evil.example/v1.0/me/todo/lists?page=2"
JUNK = [1, None, {"id": 5, "title": ["x"], "dueDateTime": "soon"}]
ODD_ANSWERS = {
    "an empty object": (200, {"json": {}}),
    "an array": (200, {"json": [1]}),
    "no JSON": (200, {"content": b"<html>Bad gateway</html>"}),
    "bytes that are no text": (200, {"content": b"\xff\xfe{"}),
    "no body": (204, {}),
    "a value that is no array": (200, {"json": {"value": "x", "id": 5}}),
    "items of the wrong types": (200, {"json": {"id": "..", "value": JUNK}}),
    "a link to another host": (200, {"json": {"value": [{"id": "a"}], "@odata.nextLink": FOREIGN}}),
    "a link that repeats": (
        200,
        {"json": {"value": [{"id": "a"}], "@odata.nextLink": f"{BASE}/me/todo/lists?$skip=1"}},
    ),
    "an error without a code": (500, {"json": {"error": "plain text"}}),
    "always throttled": (429, {"headers": {"Retry-After": "soon"}}),
}


@pytest.mark.parametrize("odd", ODD_ANSWERS)
async def test_answers_of_any_shape_neither_stop_the_run_nor_lead_it_astray(fake, odd):
    seed(fake)
    before = snapshot(fake)
    status, content = ODD_ANSWERS[odd]
    hosts: set[str] = set()

    def hook(request: httpx.Request, number: int) -> httpx.Response | None:
        hosts.add(request.url.host)
        if number == 0 or on_the_list(request):  # the temp list itself is created and deleted
            return None
        return httpx.Response(status, **content)

    async with client(fake, hook) as api:
        ok, report, _ = await run(api)
    assert ok
    for letter, title, _ in live_probe.EXPERIMENTS:
        assert f"== {letter}. {title} ==" in report
    assert report.endswith("Run completed: yes\nTemporary list deleted: yes")
    assert hosts == {"graph.microsoft.com"}
    passed_on = [(record.method, record.path.count("/")) for record in fake.requests[1:]]
    assert passed_on == [("PATCH", 4), ("GET", 4), ("DELETE", 4), ("GET", 4)]  # N, the cleanup
    assert await list_names(fake) == sorted(OWNED)
    assert snapshot(fake) == before


def test_the_experiments_have_no_way_around_the_guard():
    scripts = Path(live_probe.__file__).parent
    experiments = sorted(scripts.glob("probe_exp_*.py"))
    assert len(experiments) == 11
    for source in experiments:
        text = source.read_text(encoding="utf-8")
        for bypass in ("_send", ".client", "delete_probe_list", "httpx"):
            assert bypass not in text, f"{source.name} uses {bypass}"
    main = (scripts / "live_probe.py").read_text(encoding="utf-8")
    assert "_send" not in main and "delete_probe_list" not in main
