"""create_tasks through the real server: a task that repeats is due on the day asked for.

Real Graph was seen to take a new recurrence as asked in one shape only: sent with the due date,
its range starting on that date and naming the zone in the very words of the date. The fake holds
every other shape on another day, as real Graph did, so each case states the request and what a
GET shows of the task afterwards.
"""

import pytest
from fake_graph import FakeGraph
from fake_helpers import kept
from repeat_helpers import MOVED, sent, shown, state, weekly
from server_harness import NOW, ok, repeating, seed, serve

pytestmark = pytest.mark.anyio

DELTA = "/me/todo/lists/delta"
WORKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday")
LINK = {"url": "https://x.example/agenda", "name": "Agenda"}
LINKED = {
    "webUrl": "https://x.example/agenda",
    "displayName": "Agenda",
    "applicationName": "mstodo-mcp",
}


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph(now=NOW)


@pytest.fixture
async def ids(fake):
    return await seed(fake)


@pytest.fixture
def server(fake, ids, tmp_path):
    return serve(fake, tmp_path)


async def created(fake: FakeGraph, ids, server, **item) -> tuple[str, dict, tuple]:
    """What creating ``item`` in the default list does.

    The line of the answer after the handle, the one request that went out after the lists were
    read, and the task's due date and recurrence as a GET shows them afterwards.
    """
    tasks = f"/me/todo/lists/{ids.default}/tasks"
    summary, blank, line = (await ok(server, "create_tasks", tasks=[item])).split("\n")
    assert (summary, blank) == ("Created 1 task.", "")
    [lists, (method, path, body)] = sent(fake)
    assert (lists, method, path) == (("GET", DELTA, None), "POST", tasks)
    [task] = [task for task in fake.tasks_in(ids.default) if task["title"] == item["title"]]
    return line.split("  ", 1)[1], body, await state(fake, f"{tasks}/{task['id']}")


@pytest.mark.parametrize(
    ("repeat", "fields", "rule"),
    [
        ("daily", repeating("2026-12-10"), kept("daily", "2026-12-10")),
        (
            "every 2 days",
            repeating("2026-12-10", interval=2),
            kept("daily", "2026-12-10", interval=2),
        ),
        (
            "weekly",
            weekly("2026-12-10", "thursday"),
            kept("weekly", "2026-12-10", daysOfWeek=["thursday"]),
        ),
        (
            "weekly on thu, mon",
            weekly("2026-12-10", "monday", "thursday"),
            kept("weekly", "2026-12-10", daysOfWeek=["monday", "thursday"]),
        ),
        (
            "every 3 weeks on thursday",
            weekly("2026-12-10", "thursday", interval=3),
            kept("weekly", "2026-12-10", interval=3, daysOfWeek=["thursday"]),
        ),
        (
            "weekdays",
            weekly("2026-12-10", *WORKDAYS),
            kept("weekly", "2026-12-10", daysOfWeek=list(WORKDAYS)),
        ),
        (
            "monthly",
            repeating("2026-12-10", "absoluteMonthly", dayOfMonth=10),
            kept("absoluteMonthly", "2026-12-10", dayOfMonth=10),
        ),
        (
            "every 6 months",
            repeating("2026-12-10", "absoluteMonthly", interval=6, dayOfMonth=10),
            kept("absoluteMonthly", "2026-12-10", interval=6, dayOfMonth=10),
        ),
        (
            "yearly",
            repeating("2026-12-10", "absoluteYearly", dayOfMonth=10, month=12),
            kept("absoluteYearly", "2026-12-10", dayOfMonth=10, month=12),
        ),
    ],
)
async def test_every_rule_is_written_so_that_the_task_is_due_on_the_day_asked(
    fake, ids, server, repeat, fields, rule
):
    assert await created(fake, ids, server, title="Pay rent", due="2026-12-10", repeat=repeat) == (
        "Pay rent  (due Thu 2026-12-10; repeats)  [Tasks]",
        {"title": "Pay rent"} | fields,
        (shown("2026-12-10"), rule),
    )


@pytest.mark.parametrize(
    ("zone", "midnight"),
    [("Antarctica/Troll", "2026-12-10T00:00:00"), ("PST8PDT", "2026-12-10T08:00:00")],
)
async def test_a_zone_without_a_windows_name_is_written_by_its_own_name_in_both_places(
    fake, ids, tmp_path, zone, midnight
):
    server = serve(fake, tmp_path, timezone=zone)
    item = {"title": "Count the penguins", "due": "2026-12-10", "repeat": "daily"}
    line, body, (due, rule) = await created(fake, ids, server, **item)
    assert line == "Count the penguins  (due Thu 2026-12-10; repeats)  [Tasks]"
    assert body == {"title": "Count the penguins"} | repeating("2026-12-10", zone=zone)
    assert (body["dueDateTime"]["timeZone"], body["recurrence"]["range"]["recurrenceTimeZone"]) == (
        zone,
        zone,
    )
    assert due == {"dateTime": f"{midnight}.0000000", "timeZone": "UTC"}
    assert rule == kept("daily", "2026-12-10")


@pytest.mark.parametrize(
    ("item", "line", "fields", "rule"),
    [
        (
            {"due": "tomorrow", "repeat": "Weekly on Mon, Thu"},
            f"Stand-up notes  (due Mon 2026-12-07; repeats)  [Tasks]  + {MOVED}",
            weekly("2026-12-07", "monday", "thursday"),
            kept("weekly", "2026-12-07", daysOfWeek=["monday", "thursday"]),
        ),
        (
            {"due": "2026-12-05", "repeat": "weekdays"},
            f"Stand-up notes  (due Mon 2026-12-07; repeats)  [Tasks]  + {MOVED}",
            weekly("2026-12-07", *WORKDAYS),
            kept("weekly", "2026-12-07", daysOfWeek=list(WORKDAYS)),
        ),
        (  # what else there is to say of the new task follows
            {"due": "2026-12-06", "repeat": "every 2 weeks on mon", "links": [LINK]},
            f"Stand-up notes  (due Mon 2026-12-07; repeats)  [Tasks]  + {MOVED}; 1 link",
            weekly("2026-12-07", "monday", interval=2) | {"linkedResources": [LINKED]},
            kept("weekly", "2026-12-07", interval=2, daysOfWeek=["monday"]),
        ),
    ],
)
async def test_a_due_date_that_the_rule_does_not_name_moves_to_its_first_day_and_that_is_said(
    fake, ids, server, item, line, fields, rule
):
    assert await created(fake, ids, server, title="Stand-up notes", **item) == (
        line.format("Mon 2026-12-07"),
        {"title": "Stand-up notes"} | fields,
        (shown("2026-12-07"), rule),
    )


@pytest.mark.parametrize(
    ("item", "line", "fields", "due", "rule"),
    [
        (
            {"repeat": "Weekly on Mon, Thu"},
            "Journal  (due Mon 2026-12-07; repeats)  [Tasks]",
            weekly("2026-12-07", "monday", "thursday"),
            "2026-12-07",
            kept("weekly", "2026-12-07", daysOfWeek=["monday", "thursday"]),
        ),
        (
            {"repeat": "daily", "due": "none"},
            "Journal  (due Fri 2026-12-04, today; repeats)  [Tasks]",
            repeating("2026-12-04"),
            "2026-12-04",
            kept("daily", "2026-12-04"),
        ),
        (
            {"repeat": "yearly"},
            "Journal  (due Fri 2026-12-04, today; repeats)  [Tasks]",
            repeating("2026-12-04", "absoluteYearly", dayOfMonth=4, month=12),
            "2026-12-04",
            kept("absoluteYearly", "2026-12-04", dayOfMonth=4, month=12),
        ),
    ],
)
async def test_a_repeating_task_without_a_due_date_is_first_due_on_its_first_day_from_today(
    fake, ids, server, item, line, fields, due, rule
):
    """No date was given, so none was moved: the answer has nothing to remark."""
    assert await created(fake, ids, server, title="Journal", **item) == (
        line,
        {"title": "Journal"} | fields,
        (shown(due), rule),
    )
