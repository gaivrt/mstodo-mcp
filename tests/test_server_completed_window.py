"""find_tasks(view="completed") through the real server: the days it looks back.

Graph is asked for the tasks stamped from the day before the window on, since a stamp is a UTC
value that can lie a day before the day the user completed the task on; the first day of the
window is then cut on the day that is shown for a task.
"""

from datetime import UTC, datetime

import pytest
from fake_graph import FakeGraph
from mcp import Client
from server_harness import NOW, at, failed, ok, seed, serve, task_lines, titles, wall

pytestmark = pytest.mark.anyio

DONE = {"status": "completed"}
EASTERN = "Eastern Standard Time"


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph(now=NOW)


@pytest.fixture
async def ids(fake):
    return await seed(fake)


def finish(fake: FakeGraph, list_id: str, title: str, when: datetime) -> None:
    """A task completed through the API at ``when``: stamped with midnight UTC of that UTC date."""
    fake.now = when
    fake.add_task(list_id, title, **DONE)
    fake.now = NOW


def since(day: str) -> str:
    return f"status eq 'completed' and completedDateTime/dateTime ge '{day}T00:00:00'"


def asked(fake: FakeGraph) -> set[str]:
    """Every filter that went to Graph since the requests were last cleared."""
    return {record.params["$filter"] for record in fake.requests if "$filter" in record.params}


def days_shown(listing: str) -> dict[str, str]:
    """The completion day of every task of a listing of one list, by title."""
    return {line.split("  ")[1]: line.split("completed ")[1][:10] for line in task_lines(listing)}


async def test_the_window_is_cut_on_the_day_a_task_was_completed_on_however_it_is_stamped(
    fake, ids, tmp_path
):
    """Today is Fri 12-04 in Shanghai: a week back is Fri 11-27, which is its first day."""
    # Completed through the API: midnight UTC of the UTC date, the day before until 08:00 here.
    finish(fake, ids.work, "API, first day at 01:00", at("2026-11-27 01:00"))  # stamped 11-26
    finish(fake, ids.work, "API, first day at noon", at("2026-11-27 12:00"))
    finish(fake, ids.work, "API, the day before at 01:00", at("2026-11-26 01:00"))  # stamped 11-25
    finish(fake, ids.work, "API, the day before at noon", at("2026-11-26 12:00"))  # stamped 11-26
    finish(fake, ids.work, "API, the day before at 23:59", at("2026-11-26 23:59"))
    finish(fake, ids.work, "API, today at 01:00", at("2026-12-04 01:00"))  # stamped 12-03
    finish(fake, ids.work, "API, today at 10:00", at("2026-12-04 10:00"))
    # The completed copy that a repeating task leaves: the UTC instant of midnight here.
    fake.add_task(ids.work, "Copy, first day", **DONE, completedDateTime=wall("2026-11-27"))
    fake.add_task(ids.work, "Copy, the day before", **DONE, completedDateTime=wall("2026-11-26"))
    fake.add_task(ids.work, "Copy, today", **DONE, completedDateTime=wall("2026-12-04"))
    fake.requests.clear()

    listing = await ok(serve(fake, tmp_path), "find_tasks", view="completed", list="Work")
    assert listing.splitlines()[1] == '6 tasks, view "completed", days 7, list "Work".'
    assert days_shown(listing) == {
        "API, today at 01:00": "2026-12-04",
        "API, today at 10:00": "2026-12-04",
        "Copy, today": "2026-12-04",
        "API, first day at 01:00": "2026-11-27",
        "API, first day at noon": "2026-11-27",
        "Copy, first day": "2026-11-27",
    }
    assert asked(fake) == {since("2026-11-26")}  # the day before the window, for the stamps


async def test_west_of_utc_the_stamp_is_a_day_ahead_and_the_window_is_cut_the_same(fake, tmp_path):
    """03:00 UTC on 12-04 is 22:00 on Thu 12-03 in New York: a week back is Thu 11-26."""
    tasks = fake.add_list("Tasks", wellknown="defaultList")
    evening, morning = (
        datetime(2026, 11, 27, 1, 0, tzinfo=UTC),
        datetime(2026, 11, 26, 15, 0, tzinfo=UTC),
    )
    finish(fake, tasks, "API, first day at 20:00", evening)  # stamped 11-27
    finish(fake, tasks, "API, first day at 10:00", morning)
    finish(fake, tasks, "API, the day before at 20:00", datetime(2026, 11, 26, 1, 0, tzinfo=UTC))
    for title, day in (("Copy, first day", "2026-11-26"), ("Copy, the day before", "2026-11-25")):
        fake.add_task(tasks, title, **DONE, completedDateTime=wall(day, EASTERN))  # 05:00 UTC
    fake.requests.clear()

    server = serve(fake, tmp_path, timezone="America/New_York")
    listing = await ok(server, "find_tasks", view="completed", list="Tasks")
    assert listing.startswith("Today is Thu 2026-12-03 (America/New_York).")
    assert days_shown(listing) == dict.fromkeys(
        ("API, first day at 20:00", "API, first day at 10:00", "Copy, first day"), "2026-11-26"
    )
    assert asked(fake) == {since("2026-11-25")}


async def test_an_older_task_is_found_by_raising_days(fake, ids, tmp_path):
    finish(fake, ids.work, "Tax return", at("2026-11-04 12:00"))  # thirty days ago
    finish(fake, ids.work, "Older still", at("2026-11-03 12:00"))
    server = serve(fake, tmp_path)
    week = await ok(server, "find_tasks", view="completed")
    assert week.splitlines()[1] == '1 task, view "completed", days 7.'  # the window is named
    assert titles(week) == ["Book flights"]

    fake.requests.clear()
    month = await ok(server, "find_tasks", view="completed", days=30)
    assert month.splitlines()[1] == '2 tasks, view "completed", days 30.'
    assert titles(month) == ["Book flights", "Tax return"]
    assert asked(fake) == {since("2026-11-03")}

    fake.requests.clear()
    decade = await ok(server, "find_tasks", view="completed", days=3650)
    assert decade.splitlines()[1] == '3 tasks, view "completed", days 3650.'
    assert titles(decade) == ["Book flights", "Tax return", "Older still"]
    assert asked(fake) == {since("2016-12-05")}

    fake.requests.clear()
    assert "less than or equal to 3650" in await failed(
        server, "find_tasks", view="completed", days=3651
    )
    assert fake.requests == []


async def test_the_window_combines_with_the_other_filters(fake, ids, tmp_path):
    finish(fake, ids.work, "File report", at("2026-12-02 12:00"))
    finish(fake, ids.work, "File old report", at("2026-11-20 12:00"))
    server = serve(fake, tmp_path)
    found = await ok(server, "find_tasks", view="completed", query="report", days=3)
    assert found.splitlines()[1] == '1 task, view "completed", days 3, query "report".'
    assert titles(found) == ["File report"]


async def test_the_other_views_ask_and_answer_as_before(fake, ids, tmp_path):
    server = serve(fake, tmp_path)
    opened = await ok(server, "find_tasks", days=30)
    assert opened.splitlines()[1] == '8 tasks, view "open".'  # days is not theirs
    assert (await ok(server, "find_tasks", view="today", days=1)).splitlines()[1] == (
        '3 tasks, view "today".'
    )
    upcoming = await ok(server, "find_tasks", view="upcoming", days=1)
    assert upcoming.splitlines()[1] == '1 task, view "upcoming", days 1.'
    assert asked(fake) == {"status ne 'completed'"}


async def test_the_tool_says_what_days_means_for_each_of_the_two_views(fake, tmp_path):
    async with Client(serve(fake, tmp_path)) as client:
        [tool] = [tool for tool in (await client.list_tools()).tools if tool.name == "find_tasks"]
    days = tool.input_schema["properties"]["days"]
    assert (days["minimum"], days["maximum"], days["default"]) == (1, 3650, 7)
    assert "upcoming" in days["description"] and "completed" in days["description"]
    assert "completed in the last `days` days" in tool.description
