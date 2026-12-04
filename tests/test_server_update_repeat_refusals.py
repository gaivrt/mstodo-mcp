"""update_tasks through the real server: what it refuses of a due date and a repetition.

Each refusal stands for a request that real Graph takes and gets wrong, or that was never tried
on it. Nothing that changes the task is sent, and the line says the way that works.
"""

import copy

import pytest
from fake_graph import FakeGraph
from fake_helpers import kept
from repeat_helpers import CLEAR, DELTA, SAME, outcome, path_of, sent, shown, weekly
from server_harness import NOW, failed, handle_of, ok, repeating, seed, serve, wall

from mstodo_mcp.schedule import COMPLETED, NEEDS_DUE, NO_DATE, NOT_REWRITTEN, STATUS_APART

pytestmark = pytest.mark.anyio

FIRST_MONDAYS = kept("relativeMonthly", "2026-12-07", daysOfWeek=["monday"], index="first")
UNTIL_JUNE = kept("weekly", "2026-12-07", daysOfWeek=["monday"])
UNTIL_JUNE["range"] |= {"type": "endDate", "endDate": "2027-06-30"}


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


async def refused(fake: FakeGraph, server, handle: str, change: dict) -> str:
    """Why ``change`` was refused: what the line of the item says after the handle."""
    fake.requests.clear()
    text = await failed(server, "update_tasks", updates=[{"task": handle, **change}])
    summary, blank, line = text.split("\n")
    assert (summary, blank, line[: len(handle) + 2]) == ("No task was updated.", "", f"{handle}: ")
    return line[len(handle) + 2 :]


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"due": "none", "repeat": "weekly"}, NO_DATE),
        ({"repeat": "daily", "status": "completed"}, STATUS_APART),
        ({"due": "tomorrow", "repeat": "weekly on mon", "status": "in progress"}, STATUS_APART),
    ],
)
async def test_what_an_item_shows_by_itself_is_refused_before_anything_is_read(
    fake, server, handles, change, why
):
    assert await refused(fake, server, handles["Call dentist"], change) == why
    assert fake.requests == []


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"due": "none"}, NEEDS_DUE),  # Graph would take the recurrence away with the date
        ({"due": "none", "title": "Veg box"}, NEEDS_DUE),
        ({"due": "2026-12-09", "status": "in progress"}, STATUS_APART),
        ({"repeat": "none", "status": "completed"}, STATUS_APART),
        ({"due": "today", "status": "deferred"}, STATUS_APART),  # even where the date is so already
    ],
)
async def test_what_the_task_as_read_rules_out_is_refused_before_anything_is_changed(
    fake, ids, server, handles, change, why
):
    before = copy.deepcopy(fake.task(ids.veg))
    assert await refused(fake, server, handles["Order veg box"], change) == why
    assert sent(fake) == [("GET", DELTA, None), ("GET", path_of(ids, "veg"), None)]
    assert fake.task(ids.veg) == before


async def test_the_order_that_a_refusal_of_status_names_works(fake, ids, server, handles):
    """The item without status first, then the status in a call of its own.

    The other way round the item is refused a second time (a completed task gets no repetition),
    or changes the next occurrence of a task that was to be completed for good.
    """
    for title, change in (
        ("Call dentist", {"repeat": "daily"}),
        ("Order veg box", {"repeat": "none"}),
    ):
        handle = handles[title]
        asked = change | {"status": "completed"}
        assert await refused(fake, server, handle, asked) == STATUS_APART
        updated = await ok(server, "update_tasks", updates=[{"task": handle, **change}])
        assert updated.startswith("Updated 1 task.")
        assert (await ok(server, "complete_tasks", tasks=[handle])).startswith("Completed 1 task.")

    def states(list_id: str, title: str) -> list[str]:
        return sorted(task["status"] for task in fake.tasks_in(list_id) if task["title"] == title)

    # Made to repeat and then completed: a completed copy, and the task goes on to its next day.
    assert states(ids.default, "Call dentist") == ["completed", "notStarted"]
    # Made to stop and then completed: completed for good, nothing of it is left open.
    assert states(ids.groceries, "Order veg box") == ["completed"]


async def test_a_completed_task_gets_no_repetition(fake, ids, server):
    flights = handle_of(await ok(server, "find_tasks", view="completed"), "Book flights")
    path = path_of(ids, "flights")
    assert await refused(fake, server, flights, {"repeat": "weekly"}) == COMPLETED
    assert await refused(fake, server, flights, {"due": "tomorrow", "repeat": "daily"}) == COMPLETED
    assert sent(fake) == [("GET", DELTA, None), ("GET", path, None)]
    # Its due date alone is what it always was: one request.
    assert await outcome(fake, server, flights, path, {"due": "tomorrow"}) == (
        "Book flights  (due Sat 2026-12-05; completed 2026-12-03)  [Tasks]",
        [{"dueDateTime": wall("2026-12-05")}],
        (shown("2026-12-05"), None),
    )


async def test_the_completed_copy_of_a_repeating_task_keeps_what_it_has(fake, ids, server, handles):
    """Graph leaves the recurrence on the copy; what a change of it does was never tried."""
    await ok(server, "complete_tasks", tasks=[handles["Order veg box"]])
    [done] = [task for task in fake.tasks_in(ids.groceries) if task["status"] == "completed"]
    before = copy.deepcopy(done)
    handle = handle_of(await ok(server, "find_tasks", view="completed"), "Order veg box")
    for change in ({"due": "2026-12-09"}, {"repeat": "none"}, {"due": "none", "repeat": "none"}):
        assert await refused(fake, server, handle, change) == COMPLETED
        assert [request.method for request in fake.requests] == ["GET", "GET"]
    assert done == before


@pytest.mark.parametrize("held", [FIRST_MONDAYS, UNTIL_JUNE])
async def test_a_repetition_that_cannot_be_rewritten_is_not_given_a_new_due_date_alone(
    fake, ids, server, held
):
    """Written back for the new date it would lose its end, or what makes it the first Monday."""
    task_id = fake.add_task(ids.default, "Board meeting", **weekly("2026-12-07", "monday"))
    fake.task(task_id)["recurrence"] = copy.deepcopy(held)  # as another app made it
    before = copy.deepcopy(fake.task(task_id))
    handle = handle_of(await ok(server, "find_tasks"), "Board meeting")
    path = f"/me/todo/lists/{ids.default}/tasks/{task_id}"
    assert await refused(fake, server, handle, {"due": "2026-12-20"}) == NOT_REWRITTEN
    assert sent(fake) == [("GET", DELTA, None), ("GET", path, None)]
    assert fake.task(task_id) == before
    # The date that it has needs no rewriting.
    line = "Board meeting  (due Mon 2026-12-07; repeats)  [Tasks]"
    as_it_is = (shown("2026-12-07"), held)
    assert await outcome(fake, server, handle, path, {"due": "2026-12-07"}) == (
        f"{line}  + {SAME}",
        [],
        as_it_is,
    )


@pytest.mark.parametrize("held", [FIRST_MONDAYS, UNTIL_JUNE])
@pytest.mark.parametrize(
    ("change", "line", "patches", "due", "rule"),
    [
        (  # replaced: a rule that is given is written whatever the task had
            {"due": "2026-12-20", "repeat": "daily"},
            "Board meeting  (due Sun 2026-12-20; repeats)  [Tasks]",
            [CLEAR, repeating("2026-12-20")],
            "2026-12-20",
            kept("daily", "2026-12-20"),
        ),
        (
            {"repeat": "weekly"},
            "Board meeting  (due Mon 2026-12-07; repeats)  [Tasks]",
            [CLEAR, weekly("2026-12-07", "monday")],
            "2026-12-07",
            kept("weekly", "2026-12-07", daysOfWeek=["monday"]),
        ),
        (  # ended
            {"repeat": "none"},
            "Board meeting  (due Mon 2026-12-07)  [Tasks]",
            [{"recurrence": None}],
            "2026-12-07",
            None,
        ),
        (
            {"due": "2026-12-20", "repeat": "none"},
            "Board meeting  (due Sun 2026-12-20)  [Tasks]",
            [CLEAR, {"dueDateTime": wall("2026-12-20")}],
            "2026-12-20",
            None,
        ),
    ],
)
async def test_a_repetition_that_cannot_be_rewritten_can_be_replaced_and_ended(
    fake, ids, server, held, change, line, patches, due, rule
):
    task_id = fake.add_task(ids.default, "Board meeting", **weekly("2026-12-07", "monday"))
    fake.task(task_id)["recurrence"] = copy.deepcopy(held)
    handle = handle_of(await ok(server, "find_tasks"), "Board meeting")
    path = f"/me/todo/lists/{ids.default}/tasks/{task_id}"
    assert await outcome(fake, server, handle, path, change) == (
        line,
        patches,
        (shown(due), rule),
    )
