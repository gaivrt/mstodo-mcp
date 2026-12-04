"""Task dates in the fake Graph service: time zones, the completion date and recurrence."""

from datetime import UTC, date, datetime

import pytest
from fake_graph import Fault
from fake_helpers import (
    CST,
    EST,
    STAMP,
    api_fixture,  # noqa: F401
    at,
    error_of,
    fake_fixture,  # noqa: F401
    ids_of,
    kept,
    recurring,
    utc,
)

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("zone", "written", "stored"),
    [
        (CST, "2026-12-05T15:30:00", "2026-12-04T16:00:00.0000000"),
        (EST, "2026-12-05T15:30:00", "2026-12-05T05:00:00.0000000"),
        (EST, "2026-07-04T23:59:59", "2026-07-04T04:00:00.0000000"),  # daylight time
        ("UTC", "2026-12-05T15:30:00", "2026-12-05T00:00:00.0000000"),
        ("Asia/Tokyo", "2026-12-05T08:00:00", "2026-12-04T15:00:00.0000000"),
        ("Europe/Berlin", "2026-06-01T12:00:00.0000000", "2026-05-31T22:00:00.0000000"),
        ("America/Los_Angeles", "2026-12-05T00:00:00", "2026-12-05T08:00:00.0000000"),
    ],
)
async def test_due_and_start_dates_keep_only_the_date_in_the_written_zone(
    fake, api, zone, written, stored
):
    list_id = fake.add_list("Tasks")
    body = {"title": "t", "dueDateTime": at(written, zone), "startDateTime": at(written, zone)}
    task = (await api.post(f"/me/todo/lists/{list_id}/tasks", json=body)).json()
    assert task["dueDateTime"] == task["startDateTime"] == utc(stored)

    patched = await api.patch(
        f"/me/todo/lists/{list_id}/tasks/{task['id']}", json={"dueDateTime": at(written, zone)}
    )
    assert patched.json()["dueDateTime"] == utc(stored)


@pytest.mark.parametrize(
    ("zone", "written", "stored"),
    [
        (CST, "2026-12-05T09:15:30", "2026-12-05T01:15:30.0000000"),
        (EST, "2026-12-05T20:00:00", "2026-12-06T01:00:00.0000000"),
        (EST, "2026-07-04T09:00:00", "2026-07-04T13:00:00.0000000"),
        ("UTC", "2026-12-05T09:15:30.5", "2026-12-05T09:15:30.5000000"),
        ("Asia/Kolkata", "2026-12-05T09:00:00", "2026-12-05T03:30:00.0000000"),
    ],
)
async def test_reminder_is_a_real_instant_converted_to_utc(fake, api, zone, written, stored):
    list_id = fake.add_list("Tasks")
    body = {"title": "t", "reminderDateTime": at(written, zone)}
    task = (await api.post(f"/me/todo/lists/{list_id}/tasks", json=body)).json()
    assert task["reminderDateTime"] == utc(stored)
    assert task["isReminderOn"] is True  # implied by the reminder time


# The switch of a reminder as real Graph was seen to keep it: on exactly while there is a time.
REMIND = at("2026-12-05T09:00:00", CST)
REMINDED = utc("2026-12-05T01:00:00.0000000")


async def test_a_reminder_time_alone_switches_the_reminder_on(fake, api):
    list_id = fake.add_list("Tasks")
    body = {"title": "t", "reminderDateTime": REMIND}
    task = (await api.post(f"/me/todo/lists/{list_id}/tasks", json=body)).json()
    assert (task["isReminderOn"], task["reminderDateTime"]) == (True, REMINDED)
    url = f"/me/todo/lists/{list_id}/tasks/{fake.add_task(list_id, 'later')}"
    patched = (await api.patch(url, json={"reminderDateTime": REMIND})).json()
    assert (patched["isReminderOn"], patched["reminderDateTime"]) == (True, REMINDED)


async def test_a_reminder_time_written_with_the_switch_on_is_on_at_that_instant(fake, api):
    list_id = fake.add_list("Tasks")
    body = {"title": "t", "reminderDateTime": REMIND, "isReminderOn": True}
    task = (await api.post(f"/me/todo/lists/{list_id}/tasks", json=body)).json()
    assert (task["isReminderOn"], task["reminderDateTime"]) == (True, REMINDED)


async def test_clearing_the_reminder_time_switches_the_reminder_off(fake, api):
    list_id = fake.add_list("Tasks")
    url = f"/me/todo/lists/{list_id}/tasks/{fake.add_task(list_id, 't', reminderDateTime=REMIND)}"
    for body in ({"reminderDateTime": None}, {"isReminderOn": False, "reminderDateTime": None}):
        task = (await api.patch(url, json=body)).json()
        assert task["isReminderOn"] is False and "reminderDateTime" not in task
        await api.patch(url, json={"reminderDateTime": REMIND, "isReminderOn": True})


async def test_switching_off_a_reminder_that_keeps_its_time_changes_nothing(fake, api):
    list_id = fake.add_list("Tasks")
    url = f"/me/todo/lists/{list_id}/tasks/{fake.add_task(list_id, 't', reminderDateTime=REMIND)}"
    patched = await api.patch(url, json={"isReminderOn": False, "title": "renamed"})
    assert patched.status_code == 200
    task = patched.json()
    assert (task["title"], task["isReminderOn"], task["reminderDateTime"]) == (
        "renamed",
        True,
        REMINDED,
    )


async def test_what_graph_makes_of_a_reminder_written_off_with_a_time_is_not_guessed_at(fake, api):
    list_id = fake.add_list("Tasks")
    body = {"title": "t", "reminderDateTime": REMIND, "isReminderOn": False}
    created = await api.post(f"/me/todo/lists/{list_id}/tasks", json=body)
    assert error_of(created) == (501, "NotImplemented")
    assert fake.tasks_in(list_id) == []
    task_id = fake.add_task(list_id, "t")
    before = dict(fake.task(task_id))
    patched = await api.patch(f"/me/todo/lists/{list_id}/tasks/{task_id}", json=body)
    assert error_of(patched) == (501, "NotImplemented")
    assert fake.task(task_id) == before


async def test_what_graph_makes_of_a_reminder_written_on_without_a_time_is_not_guessed_at(
    fake, api
):
    list_id = fake.add_list("Tasks")
    created = await api.post(
        f"/me/todo/lists/{list_id}/tasks", json={"title": "t", "isReminderOn": True}
    )
    assert error_of(created) == (501, "NotImplemented")
    assert fake.tasks_in(list_id) == []
    task_id = fake.add_task(list_id, "t", reminderDateTime=REMIND)
    before = dict(fake.task(task_id))
    url = f"/me/todo/lists/{list_id}/tasks/{task_id}"
    patched = await api.patch(url, json={"isReminderOn": True, "reminderDateTime": None})
    assert error_of(patched) == (501, "NotImplemented")
    assert fake.task(task_id) == before
    kept_on = await api.patch(url, json={"isReminderOn": True})  # it has a time and keeps it
    assert (kept_on.status_code, kept_on.json()["isReminderOn"]) == (200, True)


async def test_a_switch_that_another_app_left_off_stays_off_until_the_reminder_is_written(
    fake, api
):
    """Off with a time is planted, not written; what Graph makes of it then was never seen."""
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(list_id, "t", reminderDateTime=REMIND)
    fake.task(task_id)["isReminderOn"] = False
    url = f"/me/todo/lists/{list_id}/tasks/{task_id}"
    for body in ({"title": "renamed"}, {"isReminderOn": False}):
        task = (await api.patch(url, json=body)).json()
        assert (task["isReminderOn"], task["reminderDateTime"]) == (False, REMINDED)
    task = (await api.patch(url, json={"reminderDateTime": REMIND})).json()
    assert task["isReminderOn"] is True


@pytest.mark.parametrize(
    "value",
    [
        at("2026-12-05T15:30:00", "Mars Standard Time"),
        at("2026-12-05T15:30:00", "asia/shanghai"),  # names are exact on every platform
        at("2026-12-05T15:30:00", ""),
        {"dateTime": "2026-12-05T15:30:00"},
        {"dateTime": "2026-12-05T15:30:00", "timeZone": "UTC", "extra": 1},
        at("2026-12-05T15:30:00Z"),  # offsets are ambiguous next to a timeZone
        at("2026-12-05T15:30:00+08:00", CST),
        at("2026-12-05"),
        at("2026-12-05 15:30:00"),
        at("2026-02-30T00:00:00"),
        at("soon"),
        "2026-12-05T15:30:00",
    ],
)
async def test_invalid_date_values_are_rejected(fake, api, value):
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(list_id, "t")
    before = dict(fake.task(task_id))
    for field in ("dueDateTime", "startDateTime", "reminderDateTime", "completedDateTime"):
        body = {"status": "completed", field: value}  # completed, so only the value is at fault
        created = await api.post(f"/me/todo/lists/{list_id}/tasks", json={"title": "x", **body})
        assert error_of(created) == (400, "BadRequest"), field
        if field == "completedDateTime" and isinstance(value, dict):
            continue  # a PATCH does not read it at all
        patched = await api.patch(f"/me/todo/lists/{list_id}/tasks/{task_id}", json=body)
        assert error_of(patched) == (400, "BadRequest"), field
    assert fake.tasks_in(list_id) == [before]


async def test_completing_and_reopening_sets_and_clears_the_completed_date(fake, api):
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(list_id, "t")
    url = f"/me/todo/lists/{list_id}/tasks/{task_id}"
    assert "completedDateTime" not in fake.task(task_id)

    fake.now = datetime(2026, 12, 7, 23, 59, tzinfo=UTC)
    done = (await api.patch(url, json={"status": "completed"})).json()
    assert done["status"] == "completed"
    assert done["completedDateTime"] == utc("2026-12-07T00:00:00.0000000")

    fake.now = datetime(2026, 12, 9, 1, 0, tzinfo=UTC)
    still = (await api.patch(url, json={"status": "completed", "title": "still done"})).json()
    assert still["completedDateTime"] == utc("2026-12-07T00:00:00.0000000")

    reopened = (await api.patch(url, json={"status": "inProgress"})).json()
    assert reopened["status"] == "inProgress"
    assert "completedDateTime" not in reopened
    assert "completedDateTime" not in fake.task(task_id)

    created = await api.post(
        f"/me/todo/lists/{list_id}/tasks", json={"title": "x", "status": "completed"}
    )
    assert created.json()["completedDateTime"] == utc("2026-12-09T00:00:00.0000000")


@pytest.mark.parametrize(
    ("zone", "written", "stored"),
    [
        ("UTC", "2026-11-30T00:00:00.0000000", "2026-11-30T00:00:00.0000000"),  # as it is read
        (CST, "2026-11-30T00:00:00", "2026-11-29T16:00:00.0000000"),
        (CST, "2026-11-30T07:45:00", "2026-11-29T16:00:00.0000000"),
        (EST, "2026-07-04T21:30:00", "2026-07-04T04:00:00.0000000"),  # daylight time
    ],
)
async def test_a_completion_date_written_with_a_new_task_is_cut_to_midnight_in_its_zone(
    fake, api, zone, written, stored
):
    """What real Graph did: only the day is kept, as midnight in the zone it was written in."""
    list_id = fake.add_list("Tasks")
    finished = {"status": "completed", "completedDateTime": at(written, zone)}

    posted = {"title": "posted", **finished}
    created = await api.post(f"/me/todo/lists/{list_id}/tasks", json=posted)
    assert created.status_code == 201
    assert created.json()["completedDateTime"] == utc(stored)
    seeded = fake.add_task(list_id, "seeded", **finished)
    assert fake.task(seeded)["completedDateTime"] == utc(stored)


async def test_a_patch_leaves_the_completion_date_to_the_service(fake, api):
    """Real Graph ignores completedDateTime in a PATCH, null included: the value stays its own."""
    list_id = fake.add_list("Tasks")
    tasks_url = f"/me/todo/lists/{list_id}/tasks"
    done = f"{tasks_url}/{fake.add_task(list_id, 'done', status='completed')}"
    stamp = utc("2026-12-03T00:00:00.0000000")
    assert (await api.get(done)).json()["completedDateTime"] == stamp
    fake.now = datetime(2026, 12, 8, 6, 0, tzinfo=UTC)

    for value in (at("2026-11-20T10:00:00", CST), None):
        patched = await api.patch(done, json={"title": "renamed", "completedDateTime": value})
        assert patched.status_code == 200, value
        assert (patched.json()["title"], patched.json()["status"]) == ("renamed", "completed")
        assert patched.json()["completedDateTime"] == stamp
        assert (await api.get(done)).json() == patched.json()

    # A task that is completed with a date of its own gets the automatic one all the same.
    opened = f"{tasks_url}/{fake.add_task(list_id, 'open')}"
    body = {"status": "completed", "completedDateTime": at("2026-11-20T10:00:00", CST)}
    completed = await api.patch(opened, json=body)
    assert completed.json()["completedDateTime"] == utc("2026-12-08T00:00:00.0000000")

    # On a task that stays open the property is ignored as well: no error, and no date.
    still_open = f"{tasks_url}/{fake.add_task(list_id, 'still open')}"
    ignored = await api.patch(still_open, json={"completedDateTime": at("2026-11-20T10:00:00")})
    assert ignored.status_code == 200
    assert "completedDateTime" not in ignored.json()


async def test_a_new_task_needs_to_be_completed_to_have_a_completion_date(fake, api):
    list_id = fake.add_list("Tasks")
    tasks_url = f"/me/todo/lists/{list_id}/tasks"
    when = at("2026-12-01T00:00:00")
    for status in ({}, {"status": "waitingOnOthers"}):
        body = {"title": "x", **status, "completedDateTime": when}
        assert error_of(await api.post(tasks_url, json=body)) == (400, "BadRequest"), status
    with pytest.raises(Fault):
        fake.add_task(list_id, "seeded", completedDateTime=when)
    assert fake.tasks_in(list_id) == []


async def test_completing_a_recurring_task_leaves_a_completed_copy_and_advances_the_original(
    fake, api
):
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(
        list_id,
        "Water plants",
        importance="high",
        body={"content": "balcony first"},
        dueDateTime=at("2026-12-05T00:00:00", CST),
        recurrence=recurring("daily", "2026-12-05", CST),
    )
    fake.add_step(list_id, task_id, "fill the can")
    fake.now = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    url = f"/me/todo/lists/{list_id}/tasks/{task_id}"

    response = await api.patch(url, json={"status": "completed"})
    assert response.status_code == 200
    original = response.json()
    assert original["id"] == task_id
    assert original["status"] == "notStarted"
    assert "completedDateTime" not in original
    assert original["recurrence"] == kept("daily", "2026-12-05", CST)
    assert original["dueDateTime"] == at("2026-12-06T00:00:00.0000000", CST)
    assert original["createdDateTime"] == STAMP
    assert original["lastModifiedDateTime"] == "2026-12-05T12:00:00.0000000Z"
    read = {"dueDateTime": utc("2026-12-05T16:00:00.0000000")}  # 6 Dec in China
    read["recurrence"] = kept("daily", "2026-12-05")
    assert (await api.get(url)).json() == original | read

    assert [task["id"] for task in fake.tasks_in(list_id)][0] == task_id
    (finished,) = [task for task in fake.tasks_in(list_id) if task["id"] != task_id]
    assert len(finished["id"]) == 120
    assert (finished["title"], finished["importance"]) == ("Water plants", "high")
    assert finished["body"] == {"content": "balcony first", "contentType": "text"}
    assert finished["status"] == "completed"
    assert finished["completedDateTime"] == utc("2026-12-04T16:00:00.0000000")  # 5 Dec in China
    assert finished["dueDateTime"] == utc("2026-12-04T16:00:00.0000000")
    assert finished["recurrence"] == kept("daily", "2026-12-05")
    tasks_url = f"/me/todo/lists/{list_id}/tasks"
    assert await ids_of(api, tasks_url, **{"$filter": "status eq 'completed'"}) == [finished["id"]]
    assert await ids_of(api, tasks_url, **{"$filter": "status ne 'completed'"}) == [task_id]


@pytest.mark.parametrize(
    ("kind", "interval", "zone", "due", "advanced"),
    [
        ("daily", 1, "UTC", "2026-12-05", "2026-12-06T00:00:00.0000000"),
        ("daily", 3, "UTC", "2026-12-30", "2027-01-02T00:00:00.0000000"),
        ("weekly", 1, "UTC", "2026-12-05", "2026-12-12T00:00:00.0000000"),
        ("weekly", 2, CST, "2026-12-05", "2026-12-18T16:00:00.0000000"),
        # Across the end of daylight time the due date stays at local midnight.
        ("weekly", 1, EST, "2026-10-31", "2026-11-07T05:00:00.0000000"),
        ("absoluteMonthly", 1, "UTC", "2026-12-05", "2027-01-05T00:00:00.0000000"),
        ("absoluteMonthly", 1, "UTC", "2027-01-31", "2027-02-28T00:00:00.0000000"),
        ("absoluteMonthly", 3, "UTC", "2026-11-15", "2027-02-15T00:00:00.0000000"),
        ("absoluteYearly", 1, "UTC", "2026-12-05", "2027-12-05T00:00:00.0000000"),
        ("absoluteYearly", 2, "UTC", "2028-02-29", "2030-02-28T00:00:00.0000000"),
    ],
)
async def test_recurrence_advances_the_due_date_by_one_period(
    fake, api, kind, interval, zone, due, advanced
):
    day = date.fromisoformat(due)
    named = {
        "daily": {},
        "weekly": {"daysOfWeek": [f"{day:%A}".lower()]},
        "absoluteMonthly": {"dayOfMonth": day.day},
        "absoluteYearly": {"dayOfMonth": day.day, "month": day.month},
    }
    rule = recurring(kind, due, zone, interval=interval, **named[kind])
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(list_id, "t", dueDateTime=at(f"{due}T00:00:00", zone), recurrence=rule)
    url = f"/me/todo/lists/{list_id}/tasks/{task_id}"
    assert (await api.patch(url, json={"status": "completed"})).status_code == 200
    assert (await api.get(url)).json()["dueDateTime"] == utc(advanced)


async def test_recurring_task_can_be_completed_again_and_again(fake, api):
    list_id = fake.add_list("Tasks")
    weekly = recurring("weekly", "2026-12-05", "UTC", daysOfWeek=["saturday"])
    task_id = fake.add_task(list_id, "t", dueDateTime=at("2026-12-05T00:00:00"), recurrence=weekly)
    url = f"/me/todo/lists/{list_id}/tasks/{task_id}"
    dues = [
        (await api.patch(url, json={"status": "completed"})).json()["dueDateTime"] for _ in range(3)
    ]
    assert dues == [utc(f"2026-12-{day}T00:00:00.0000000") for day in (12, 19, 26)]
    finished = [task for task in fake.tasks_in(list_id) if task["status"] == "completed"]
    assert [task["dueDateTime"] for task in finished] == [
        utc(f"2026-12-{day:02}T00:00:00.0000000") for day in (5, 12, 19)
    ]
    assert len({task["id"] for task in fake.tasks_in(list_id)}) == 4

    # Dropping the recurrence in the same request is a plain completion.
    last = (await api.patch(url, json={"status": "completed", "recurrence": None})).json()
    assert (last["id"], last["status"]) == (task_id, "completed")
    assert len(fake.tasks_in(list_id)) == 4
