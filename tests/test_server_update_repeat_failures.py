"""update_tasks through the real server: a change of a due date and a repetition cut short.

Where a task must lose its due date and its repetition before the new ones are written, a failure
between the two requests leaves it without both. The line then says what is gone and which due
and repeat finish the change; sent again with them, the item ends in the task that was asked for.
"""

import itertools
import json
import re

import httpx
import pytest
from fake_graph import FakeGraph
from fake_helpers import kept
from repeat_helpers import CLEAR, DELTA, outcome, path_of, sent, shown, state, weekly
from server_harness import (
    NOW,
    TO_CHECK,
    LapsingAuth,
    breaking,
    failed,
    graph_request,
    ok,
    one_at_a_time,
    repeating,
    seed,
    serve,
    wall,
)

from mstodo_mcp.auth import NOT_SIGNED_IN

pytestmark = pytest.mark.anyio

UNREACHABLE = "No valid answer from Microsoft Graph ({})."
BROKEN = UNREACHABLE.format("ConnectError: All connection attempts failed")
TIMED_OUT = UNREACHABLE.format(
    "ReadTimeout: Graph answered PATCH with 504 Gateway Timeout: "
    "the request may or may not have been carried out"
)
UNSURE = "The task may or may not have been changed: check with get_tasks before trying again."
ONE_TO_CHECK = f"1 task: 1 to check. {TO_CHECK}"  # the summary over an item that was cut short
AS_BEFORE = "No task was updated."  # the summary over an item that left the task as it was
REMOVED = (
    "The due date and the repetition this task had ({}) were removed to make way for the new "
    "ones, and the request that writes those, with the rest of this item,"
)
FRIDAYS = "due Fri 2026-12-04, repeating every week on Fri"
# The veg box, due every Friday, is to be due on a Wednesday and keep its rule.
VEG = {"due": "2026-12-09", "title": "Veg box"}
VEG_WRITTEN = {"title": "Veg box"} | weekly("2026-12-09", "wednesday")
VEG_LINE = "Veg box  (due Wed 2026-12-09; repeats)  [🛒 Groceries]"
WEDNESDAYS = (shown("2026-12-09"), kept("weekly", "2026-12-09", daysOfWeek=["wednesday"]))
AS_IT_WAS = (shown("2026-12-04"), kept("weekly", "2026-12-04", daysOfWeek=["friday"]))
VEG_AGAIN = {"due": "2026-12-09", "repeat": "every week"}


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph(now=NOW)


@pytest.fixture
async def ids(fake):
    return await seed(fake)


@pytest.fixture
def server(fake, ids, tmp_path):
    return serve(fake, tmp_path)


@pytest.fixture
async def handles(fake, server) -> dict[str, str]:
    """The handle of every open task by title, as one find_tasks call shows them."""
    lines = (await ok(server, "find_tasks")).split("\n\n")[1].splitlines()
    fake.requests.clear()
    return {line.split("  ")[1]: line.split("  ")[0] for line in lines}


def losing(fake: FakeGraph, nth: int) -> httpx.MockTransport:
    """The fake's transport on which PATCH number ``nth`` is carried out and then answered 504."""
    count = itertools.count(1)

    async def handle(request: httpx.Request) -> httpx.Response:
        response = await fake.transport.handle_async_request(request)
        if request.method == "PATCH" and next(count) == nth:
            return httpx.Response(504, headers={"Retry-After": "0"})
        return response

    return httpx.MockTransport(handle)


async def cut(server, handle: str, change: dict, summary: str = ONE_TO_CHECK) -> str:
    """The line of an item that failed, after its handle; ``summary`` is what stands above it."""
    text = await failed(server, "update_tasks", updates=[{"task": handle, **change}])
    said, blank, line = text.split("\n")
    assert (said, blank, line[: len(handle) + 2]) == (summary, "", f"{handle}: ")
    return line[len(handle) + 2 :]


def named(line: str) -> dict:
    """The due and the repeat that a line names for sending the item again."""
    [values] = re.findall(r'due: "([^"]+)" and repeat: "([^"]+)"', line)
    return dict(zip(("due", "repeat"), values, strict=True))


# --- the request after the clear fails ---------------------------------------------------


@pytest.mark.parametrize(
    ("name", "change", "had", "again", "written", "line", "due", "rule"),
    [
        ("veg", VEG, FRIDAYS, VEG_AGAIN, VEG_WRITTEN, VEG_LINE, *WEDNESDAYS),
        (  # the repetition was to end and the date to change
            "veg",
            {"due": "2026-12-09", "repeat": "none"},
            FRIDAYS,
            {"due": "2026-12-09", "repeat": "none"},
            {"dueDateTime": wall("2026-12-09")},
            "Order veg box  (due Wed 2026-12-09)  [🛒 Groceries]",
            shown("2026-12-09"),
            None,
        ),
        (  # a plain task that was due on another day
            "dentist",
            {"due": "2026-12-10", "repeat": "every 2 months"},
            "due Fri 2026-12-04, not repeating",
            {"due": "2026-12-10", "repeat": "every 2 months"},
            repeating("2026-12-10", "absoluteMonthly", interval=2, dayOfMonth=10),
            "Call dentist  (due Thu 2026-12-10; repeats; reminder 2026-12-04 15:00)  [Tasks]",
            shown("2026-12-10"),
            kept("absoluteMonthly", "2026-12-10", interval=2, dayOfMonth=10),
        ),
        (  # the date named is the one that the rule moved it to
            "expense",
            {"due": "2026-12-03"},
            "due Wed 2026-12-02, repeating every week on Mon, Wed",
            {"due": "2026-12-07", "repeat": "every week on mon, wed"},
            weekly("2026-12-07", "monday", "wednesday"),
            "Submit expense report  (due Mon 2026-12-07; high; repeats; "
            "reminder 2026-12-02 09:00; note; attachments; #Finance; #Urgent)  [Work]",
            shown("2026-12-07"),
            kept("weekly", "2026-12-07", daysOfWeek=["monday", "wednesday"]),
        ),
    ],
)
async def test_a_write_that_graph_refuses_after_the_clear_says_what_is_gone_and_what_finishes_it(
    fake, ids, server, handles, tmp_path, name, change, had, again, written, line, due, rule
):
    path, title = path_of(ids, name), fake.task(getattr(ids, name))["title"]
    handle = handles[title]
    refusing = serve(fake, tmp_path, transport=breaking(fake, 4, status=403))
    said = await cut(refusing, handle, change)
    assert said == (
        f"{REMOVED.format(had)} failed, so none of that was applied. To finish the change, send "
        f'this item again with due: "{again["due"]}" and repeat: "{again["repeat"]}". '
        "The failure: Graph API error 403 (Forbidden): Injected failure."
    )
    cleared = [("GET", DELTA, None), ("GET", path, None), ("PATCH", path, CLEAR)]
    assert sent(fake)[:3] == cleared and len(fake.requests) == 4
    assert await state(fake, path) == (None, None)
    assert fake.task(getattr(ids, name))["title"] == title  # nothing else of the item either
    # Sent again with the due and the repeat that the line names, the item is one request.
    assert named(said) == again
    assert await outcome(fake, server, handle, path, change | again) == (
        line,
        [written],
        (due, rule),
    )


async def test_a_sign_in_lost_after_the_clear_says_the_same_and_how_to_sign_in(
    fake, ids, server, handles, tmp_path
):
    path, veg = path_of(ids, "veg"), handles["Order veg box"]
    lapsing = serve(fake, tmp_path, auth=LapsingAuth(fake, 3))  # the lists, the task, the clear
    said = await cut(lapsing, veg, VEG)
    assert said == (
        f"{REMOVED.format(FRIDAYS)} failed, so none of that was applied. To finish the change, "
        'send this item again with due: "2026-12-09" and repeat: "every week". '
        f"The failure: {NOT_SIGNED_IN}"
    )
    assert sent(fake) == [("GET", DELTA, None), ("GET", path, None), ("PATCH", path, CLEAR)]
    assert await state(fake, path) == (None, None)
    assert await outcome(fake, server, veg, path, VEG | named(said)) == (
        VEG_LINE,
        [VEG_WRITTEN],
        WEDNESDAYS,
    )


async def test_a_write_that_never_arrives_after_the_clear_may_or_may_not_have_been_made(
    fake, ids, server, handles, tmp_path
):
    path, veg = path_of(ids, "veg"), handles["Order veg box"]
    said = await cut(serve(fake, tmp_path, transport=breaking(fake, 4)), veg, VEG)
    assert said == (
        f"{REMOVED.format(FRIDAYS)} may or may not have been written: check with get_tasks. "
        f'{BROKEN} If it was not written, send this item again with due: "2026-12-09" and '
        'repeat: "every week".'
    )
    assert await state(fake, path) == (None, None)  # it was not
    assert await outcome(fake, server, veg, path, VEG | named(said)) == (
        VEG_LINE,
        [VEG_WRITTEN],
        WEDNESDAYS,
    )


async def test_a_write_whose_answer_is_lost_after_the_clear_was_made_and_may_be_sent_again(
    fake, ids, server, handles, tmp_path
):
    path, veg = path_of(ids, "veg"), handles["Order veg box"]
    said = await cut(serve(fake, tmp_path, transport=losing(fake, 2)), veg, VEG)
    assert said == (
        f"{REMOVED.format(FRIDAYS)} may or may not have been written: check with get_tasks. "
        f'{TIMED_OUT} If it was not written, send this item again with due: "2026-12-09" and '
        'repeat: "every week".'
    )
    assert [request.method for request in fake.requests] == ["GET", "GET", "PATCH", "PATCH"]
    assert await state(fake, path) == WEDNESDAYS  # it was
    # Sent again all the same, the item finds the due date and the rule as asked already.
    assert await outcome(fake, server, veg, path, VEG | named(said)) == (
        VEG_LINE,
        [{"title": "Veg box"}],
        WEDNESDAYS,
    )


async def test_the_other_items_of_the_call_go_on_when_one_is_cut_short(
    fake, ids, handles, tmp_path, monkeypatch
):
    # In order: the lists, the read of the veg box, the dentist, the clear, the write.
    one_at_a_time(monkeypatch)
    veg, dentist = handles["Order veg box"], handles["Call dentist"]
    refusing = serve(fake, tmp_path, transport=breaking(fake, 5, status=403))
    updates = [{"task": veg, **VEG}, {"task": dentist, "importance": "high"}]
    text = await ok(refusing, "update_tasks", updates=updates)
    assert text.split("\n") == [
        f"2 tasks: 1 updated, 1 to check. {TO_CHECK}",
        "",
        f"{veg}: {REMOVED.format(FRIDAYS)} failed, so none of that was applied. To finish the "
        'change, send this item again with due: "2026-12-09" and repeat: "every week". '
        "The failure: Graph API error 403 (Forbidden): Injected failure.",
        f"{dentist}  Call dentist  (due Fri 2026-12-04, today; high; reminder 2026-12-04 15:00)"
        "  [Tasks]",
    ]
    assert fake.requests[4].json == VEG_WRITTEN and len(fake.requests) == 5


async def test_a_task_deleted_right_after_the_clear_is_gone_like_any_other(
    fake, ids, handles, tmp_path
):
    path, veg = path_of(ids, "veg"), handles["Order veg box"]

    async def handle(request: httpx.Request) -> httpx.Response:
        response = await fake.transport.handle_async_request(request)
        if request.method == "PATCH":  # the clear: another app deletes the task a moment later
            await graph_request(fake, "DELETE", path)
        return response

    racing = serve(fake, tmp_path, transport=httpx.MockTransport(handle))
    assert await cut(racing, veg, VEG, AS_BEFORE) == (
        "This task no longer exists (deleted or moved in another app?). "
        "Run find_tasks to look it up again."
    )
    assert await cut(racing, veg, VEG, AS_BEFORE) == (
        f"Unknown task '{veg}'. Run find_tasks to look it up first."
    )


# --- the clear itself fails --------------------------------------------------------------


async def test_a_clear_that_graph_refuses_changes_nothing(fake, ids, handles, tmp_path):
    path, veg = path_of(ids, "veg"), handles["Order veg box"]
    refusing = serve(fake, tmp_path, transport=breaking(fake, 3, status=403))
    said = await cut(refusing, veg, VEG, AS_BEFORE)
    assert said == "Graph API error 403 (Forbidden): Injected failure."
    assert sent(fake) == [("GET", DELTA, None), ("GET", path, None), ("PATCH", path, CLEAR)]
    assert await state(fake, path) == AS_IT_WAS


async def test_a_sign_in_lost_before_the_clear_changes_nothing(fake, ids, handles, tmp_path):
    path, veg = path_of(ids, "veg"), handles["Order veg box"]
    lapsing = serve(fake, tmp_path, auth=LapsingAuth(fake, 2))  # the lists, the task
    assert await cut(lapsing, veg, VEG, AS_BEFORE) == NOT_SIGNED_IN
    assert sent(fake) == [("GET", DELTA, None), ("GET", path, None)]
    assert await state(fake, path) == AS_IT_WAS


@pytest.mark.parametrize("arrives", [False, True])
async def test_a_clear_without_an_answer_names_what_is_right_to_send_either_way(
    fake, ids, server, handles, tmp_path, arrives
):
    """Sent again as it was, the item would give a task that lost its rule a date and no rule."""
    path, veg = path_of(ids, "veg"), handles["Order veg box"]
    transport = losing(fake, 1) if arrives else breaking(fake, 3)
    said = await cut(serve(fake, tmp_path, transport=transport), veg, VEG)
    assert said == (
        f"{TIMED_OUT if arrives else BROKEN} {UNSURE} It was the request that removes the due "
        f"date and the repetition this task has ({FRIDAYS}) to make way for the new ones, and "
        'nothing else of this item was sent: when trying again, give due: "2026-12-09" and '
        'repeat: "every week", which is right whether they were removed or not.'
    )
    assert await state(fake, path) == ((None, None) if arrives else AS_IT_WAS)
    assert fake.task(ids.veg)["title"] == "Order veg box"
    assert await outcome(fake, server, veg, path, VEG | named(said)) == (
        VEG_LINE,
        [VEG_WRITTEN] if arrives else [CLEAR, VEG_WRITTEN],
        WEDNESDAYS,
    )


@pytest.mark.parametrize(
    ("name", "change", "shows"),
    [
        ("veg", VEG, FRIDAYS),
        (
            "dentist",
            {"due": "2026-12-10", "repeat": "monthly"},
            "due Fri 2026-12-04, not repeating",
        ),
    ],
)
async def test_a_clear_that_graph_answers_with_the_task_as_it_was_stops_the_item(
    fake, ids, handles, tmp_path, name, change, shows
):
    asked = []

    async def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "PATCH":  # a Graph that takes the request and changes nothing
            asked.append(json.loads(request.content))
            request = httpx.Request("GET", request.url, headers=request.headers)
        return await fake.transport.handle_async_request(request)

    title = fake.task(getattr(ids, name))["title"]
    deaf = serve(fake, tmp_path, transport=httpx.MockTransport(handle))
    assert await cut(deaf, handles[title], change) == (
        "Graph was asked to remove the due date and the repetition of this task, to make way for "
        f"the new ones, and answered with a task that still shows: {shows}. Nothing more was "
        "sent, so nothing else of this item was applied: check the task with get_tasks."
    )
    assert asked == [CLEAR]
