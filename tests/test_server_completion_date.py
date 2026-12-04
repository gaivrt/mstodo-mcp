"""The day a task is shown as completed on, through the real server.

Graph stamps a completed task with midnight UTC of the UTC date of that moment, which for a part
of every day is not the user's date. While the task was last changed on that UTC date, the
change tells the day.
"""

from datetime import UTC, datetime

import pytest
from fake_graph import FakeGraph
from server_harness import NOW, at, handle_of, ok, seed, serve, task_lines, titles, wall

pytestmark = pytest.mark.anyio


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph(now=NOW)


@pytest.fixture
async def ids(fake):
    return await seed(fake)


def stamp_of(fake: FakeGraph, task_id: str) -> str:
    return fake.task(task_id)["completedDateTime"]["dateTime"][:19]


async def completed_line(server, title: str) -> str:
    listing = await ok(server, "find_tasks", view="completed")
    [line] = [line for line in task_lines(listing) if line.split("  ")[1] == title]
    return line


async def test_a_task_completed_after_midnight_east_of_utc_was_completed_today(fake, ids, tmp_path):
    """01:00 on the 4th in Shanghai is 17:00 UTC on the 3rd, the date that Graph stamps."""
    fake.now = at("2026-12-04 01:00")
    server = serve(fake, tmp_path)
    passport = handle_of(await ok(server, "find_tasks"), "Renew passport")
    answer = await ok(server, "complete_tasks", tasks=[passport])
    assert stamp_of(fake, ids.passport) == "2026-12-03T00:00:00"
    assert "Renew passport  (completed 2026-12-04; low)" in answer
    assert "(completed 2026-12-04; low)" in await completed_line(server, "Renew passport")
    assert "Status: completed 2026-12-04" in await ok(server, "get_tasks", tasks=[passport])


async def test_a_task_completed_in_the_evening_west_of_utc_was_completed_today(fake, ids, tmp_path):
    """20:00 on the 3rd in New York is 01:00 UTC on the 4th, the date that Graph stamps."""
    fake.now = datetime(2026, 12, 4, 1, 0, tzinfo=UTC)
    server = serve(fake, tmp_path, timezone="America/New_York")
    listing = await ok(server, "find_tasks")
    assert listing.startswith("Today is Thu 2026-12-03 (America/New_York).")
    passport = handle_of(listing, "Renew passport")
    answer = await ok(server, "complete_tasks", tasks=[passport])
    assert stamp_of(fake, ids.passport) == "2026-12-04T00:00:00"
    assert "Renew passport  (completed 2026-12-03; low)" in answer
    assert "(completed 2026-12-03; low)" in await completed_line(server, "Renew passport")


async def test_a_completed_task_changed_on_a_later_utc_date_shows_the_date_of_its_stamp(
    fake, ids, tmp_path
):
    """The last change then says nothing of the completion: the date is read as it is written."""
    fake.now = at("2026-12-04 01:00")
    server = serve(fake, tmp_path)
    passport = handle_of(await ok(server, "find_tasks"), "Renew passport")
    await ok(server, "complete_tasks", tasks=[passport])
    fake.now = at("2026-12-04 07:30")  # 23:30 UTC, still the 3rd there
    await ok(server, "update_tasks", updates=[{"task": passport, "append_note": "Paid."}])
    assert "(completed 2026-12-04; low; note)" in await completed_line(server, "Renew passport")
    fake.now = at("2026-12-04 08:00")  # midnight UTC: the 4th there
    await ok(server, "update_tasks", updates=[{"task": passport, "append_note": "Filed."}])
    assert stamp_of(fake, ids.passport) == "2026-12-03T00:00:00"
    assert "(completed 2026-12-03; low; note)" in await completed_line(server, "Renew passport")


async def test_the_copy_that_a_repeating_task_leaves_is_read_as_before(fake, ids, tmp_path):
    """Its stamp is midnight of the user's day, not of a UTC date: the last change is not asked."""
    fake.now = at("2026-12-04 01:00")
    server = serve(fake, tmp_path)
    veg = handle_of(await ok(server, "find_tasks"), "Order veg box")
    await ok(server, "complete_tasks", tasks=[veg])
    [copy] = [task for task in fake.tasks_in(ids.groceries) if task["status"] == "completed"]
    assert copy["completedDateTime"]["dateTime"][:19] == "2026-12-03T16:00:00"
    assert "(due Fri 2026-12-04; completed 2026-12-04; repeats)" in await completed_line(
        server, "Order veg box"
    )
    fake.add_task(ids.work, "Posted", status="completed", completedDateTime=wall("2026-12-02"))
    assert "(completed 2026-12-02)" in await completed_line(server, "Posted")


async def test_the_completed_view_is_in_the_order_of_the_days_that_are_shown(fake, ids, tmp_path):
    """Newest first: a task stamped with the day before comes first when it was completed last."""
    server = serve(fake, tmp_path)
    handles = await ok(server, "find_tasks")
    fake.now = at("2026-12-03 22:00")  # the 3rd in Shanghai and in UTC
    await ok(server, "complete_tasks", tasks=[handle_of(handles, "Call dentist")])
    fake.now = at("2026-12-04 00:30")  # the 4th in Shanghai: a stamp of local midnight says so
    fake.add_task(ids.work, "Copy", status="completed", completedDateTime=wall("2026-12-04"))
    fake.now = at("2026-12-04 01:00")  # the 4th in Shanghai, stamped with the 3rd
    await ok(server, "complete_tasks", tasks=[handle_of(handles, "Renew passport")])
    listing = await ok(server, "find_tasks", view="completed")
    assert titles(listing) == ["Renew passport", "Copy", "Call dentist", "Book flights"]
    assert [line.split("completed ")[1][:10] for line in task_lines(listing)] == [
        "2026-12-04",
        "2026-12-04",
        "2026-12-03",
        "2026-12-03",
    ]
