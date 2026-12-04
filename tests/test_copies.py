"""The copy a move creates of a task, and what has to be the same in the task and its copy."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from repeat_helpers import shown, weekly
from server_harness import SHANGHAI, repeating, wall

from mstodo_mcp import bodies, copies
from mstodo_mcp.items import NewTask
from mstodo_mcp.model import Task, TaskList

NEW_YORK = ZoneInfo("America/New_York")
WORK = TaskList("list-1", "Work", "none", False, True)
REMINDER = {"dateTime": "2026-12-06T01:30:00.0000000", "timeZone": "UTC"}
STAMPED = {"dateTime": "2026-12-03T00:00:00.0000000", "timeZone": "UTC"}  # by Graph: midnight UTC
PARTS = (
    "title",
    "note",
    "importance",
    "categories",
    "status",
    "due date",
    "start date",
    "reminder",
    "completion date",
    "repetition",
    "steps",
    "links",
)


def read(**fields) -> dict:
    """A task as a GET returns it: what every task has, and ``fields``."""
    return {
        "id": "task-1",
        "title": "Plain",
        "body": {"content": "", "contentType": "text"},
        "importance": "normal",
        "status": "notStarted",
        "categories": [],
        "isReminderOn": False,
        "hasAttachments": False,
        "createdDateTime": "2026-11-20T06:03:00.0000000Z",
        "lastModifiedDateTime": "2026-12-03T17:00:00.0000000Z",
    } | fields


def returned(recurrence: dict) -> dict:
    """A written recurrence as a GET returns it: its pattern filled up, its range in UTC."""
    filler = {"month": 0, "dayOfMonth": 0, "daysOfWeek": [], "firstDayOfWeek": "sunday"}
    span = recurrence["range"] | {"recurrenceTimeZone": "UTC", "endDate": "0001-01-01"}
    return {"pattern": filler | {"index": "first"} | recurrence["pattern"], "range": span}


def new_copy(raw: dict, links: list[dict] = (), zone: ZoneInfo = SHANGHAI) -> dict:
    return copies.new_copy(Task.from_graph(raw, WORK, zone), raw, list(links), zone)


def kept(raw: dict, steps: list[dict] = (), links: list[dict] = ()) -> dict:
    task = Task.from_graph(raw, WORK, SHANGHAI)
    return copies.kept(task, raw, list(steps), list(links), SHANGHAI)


def differing(one: dict, other: dict) -> list[str]:
    """The parts in which two tasks, as read, differ for a move."""
    return copies.differences(kept(one), kept(other))


def test_a_plain_task_is_copied_as_create_tasks_would_make_it():
    assert new_copy(read()) == {"title": "Plain"}


def test_what_graph_returns_as_data_goes_back_as_it_came():
    note = {"content": "line 1\r\nline 2", "contentType": "text"}
    raw = read(
        title="Plan the quarter",
        body=note,
        importance="high",
        status="waitingOnOthers",
        categories=["Work", "Q4"],
    )
    assert new_copy(raw) == {
        "title": "Plan the quarter",
        "body": note,
        "importance": "high",
        "status": "waitingOnOthers",
        "categories": ["Work", "Q4"],
    }


def test_a_reminder_that_is_on_is_written_as_create_tasks_writes_one():
    """Not as it came, a UTC instant: as the wall time in the zone of the user, switched on."""
    copy = new_copy(read(isReminderOn=True, reminderDateTime=REMINDER))
    written = {"reminderDateTime": wall("2026-12-06T09:30:00"), "isReminderOn": True}
    assert copy == {"title": "Plain"} | written
    assert written == bodies.reminder_at(datetime(2026, 12, 6, 9, 30, tzinfo=SHANGHAI), SHANGHAI)
    item = NewTask(title="Plain", reminder="2026-12-06 09:30")
    assert copy == bodies.new_task(item, SHANGHAI, date(2026, 12, 4))
    west = new_copy(read(isReminderOn=True, reminderDateTime=REMINDER), zone=NEW_YORK)
    assert west["reminderDateTime"] == wall("2026-12-05T20:30:00", "Eastern Standard Time")


def test_a_formatted_note_is_sent_with_its_kind():
    note = {"content": "<p>para <b>bold</b></p>", "contentType": "html"}
    assert new_copy(read(body=note))["body"] == note


def test_the_time_left_on_a_reminder_that_is_off_is_not_copied():
    assert new_copy(read(isReminderOn=False, reminderDateTime=REMINDER)) == {"title": "Plain"}


def test_a_reminder_counts_only_while_it_is_on():
    later = REMINDER | {"dateTime": "2026-12-06T01:31:00.0000000"}
    off = kept(read(isReminderOn=False))
    assert kept(read(isReminderOn=False, reminderDateTime=REMINDER)) == off
    on = kept(read(isReminderOn=True, reminderDateTime=REMINDER))
    assert copies.differences(on, kept(read(isReminderOn=True, reminderDateTime=later))) == [
        "reminder"
    ]
    assert copies.differences(on, off) == ["reminder"]
    assert copies.differences(off, on) == ["reminder"]


def test_a_day_is_written_again_as_midnight_in_the_zone_of_the_user():
    """Its returned form is a UTC instant: written back as it came, the day would move."""
    raw = read(dueDateTime=shown("2026-12-07"), startDateTime=shown("2026-12-05"))
    assert new_copy(raw) == {
        "title": "Plain",
        "dueDateTime": wall("2026-12-07T00:00:00"),
        "startDateTime": wall("2026-12-05T00:00:00"),
    }
    west = read(dueDateTime={"dateTime": "2026-12-07T05:00:00.0000000", "timeZone": "UTC"})
    assert new_copy(west, zone=NEW_YORK)["dueDateTime"] == {
        "dateTime": "2026-12-07T00:00:00",
        "timeZone": "Eastern Standard Time",
    }


def test_a_completed_task_is_copied_with_the_day_it_shows_and_without_a_repetition():
    """Stamped by Graph with midnight UTC of the 3rd, and done on the 4th in Shanghai (01:00)."""
    raw = read(
        status="completed",
        completedDateTime=STAMPED,
        dueDateTime=shown("2026-12-04"),
        recurrence=returned(weekly("2026-12-04", "friday")["recurrence"]),
    )
    assert new_copy(raw) == {
        "title": "Plain",
        "status": "completed",
        "completedDateTime": wall("2026-12-04T00:00:00"),
        "dueDateTime": wall("2026-12-04T00:00:00"),
    }


@pytest.mark.parametrize(
    "written",
    [
        repeating("2026-12-04"),
        repeating("2026-12-04", interval=3),
        weekly("2026-12-02", "monday", "wednesday"),
        weekly("2026-12-05", "tuesday", "saturday", interval=2),
        repeating("2026-12-04", "absoluteMonthly", dayOfMonth=4),
        repeating("2026-12-31", "absoluteMonthly", interval=2, dayOfMonth=31),
        repeating("2026-12-04", "absoluteYearly", dayOfMonth=4, month=12),
    ],
)
def test_a_repeating_task_is_copied_in_the_one_shape_that_is_written(written):
    day = written["recurrence"]["range"]["startDate"]
    raw = read(dueDateTime=shown(day), recurrence=returned(written["recurrence"]))
    assert new_copy(raw) == {"title": "Plain"} | {
        "dueDateTime": wall(f"{day}T00:00:00"),
        "recurrence": written["recurrence"],
    }


def test_the_week_start_of_a_weekly_rule_goes_along():
    written = repeating(
        "2026-12-05", "weekly", daysOfWeek=["tuesday", "saturday"], firstDayOfWeek="monday"
    )
    raw = read(dueDateTime=shown("2026-12-05"), recurrence=returned(written["recurrence"]))
    assert new_copy(raw)["recurrence"] == written["recurrence"]


def test_links_go_inline_with_what_they_have():
    links = [
        {
            "id": "link-1",
            "webUrl": "https://example.com/pr/1",
            "applicationName": "GitHub",
            "displayName": "PR 1",
            "externalId": "pr-1",
        },
        {
            "id": "link-2",
            "webUrl": "https://example.com",
            "applicationName": "",
            "externalId": None,
        },
    ]
    assert new_copy(read(), links)["linkedResources"] == [
        {
            "webUrl": "https://example.com/pr/1",
            "displayName": "PR 1",
            "applicationName": "GitHub",
            "externalId": "pr-1",
        },
        {"webUrl": "https://example.com"},
    ]


def test_steps_are_made_one_by_one_in_the_order_graph_gave():
    steps = [
        {"id": "b", "displayName": "second made, first returned", "isChecked": True},
        {"id": "a", "displayName": "another", "isChecked": False, "createdDateTime": "x"},
    ]
    assert copies.new_steps(steps) == [
        {"displayName": "second made, first returned", "isChecked": True},
        {"displayName": "another", "isChecked": False},
    ]


def test_a_task_and_its_true_copy_differ_in_nothing():
    raw = read(
        title="Plan the quarter",
        body={"content": "line 1\nline 2", "contentType": "text"},
        importance="high",
        categories=["Work", "Q4"],
        dueDateTime=shown("2026-12-05"),
        startDateTime=shown("2026-12-04"),
        isReminderOn=True,
        reminderDateTime=REMINDER,
        recurrence=returned(weekly("2026-12-05", "tuesday", "saturday")["recurrence"]),
    )
    steps = [{"displayName": "one", "isChecked": True}, {"displayName": "two", "isChecked": False}]
    links = [{"webUrl": "https://example.com", "displayName": "A page", "applicationName": "Web"}]
    original = kept(raw, steps, links)
    assert tuple(original) == PARTS
    later = raw | {"id": "task-2", "createdDateTime": "2026-12-04T03:00:00.0000000Z"}
    assert copies.differences(original, kept(later, steps, links)) == []


@pytest.mark.parametrize(
    ("part", "change"),
    [
        ("title", {"title": "Plan the quarter!"}),
        ("note", {"body": {"content": "other words", "contentType": "text"}}),
        ("note", {"body": {"content": "a note", "contentType": "html"}}),  # the same words
        ("importance", {"importance": "normal"}),
        ("categories", {"categories": ["Work"]}),
        ("status", {"status": "notStarted"}),
        ("due date", {"dueDateTime": shown("2026-12-06")}),
        ("due date", {"dueDateTime": None}),
        ("start date", {"startDateTime": shown("2026-12-05")}),
        ("reminder", {"isReminderOn": False}),
        ("reminder", {"reminderDateTime": REMINDER | {"dateTime": "2026-12-06T01:31:00.0000000"}}),
    ],
)
def test_each_part_that_differs_is_named(part, change):
    raw = read(
        title="Plan the quarter",
        body={"content": "a note", "contentType": "text"},
        importance="high",
        status="inProgress",
        categories=["Work", "Q4"],
        dueDateTime=shown("2026-12-05"),
        startDateTime=shown("2026-12-04"),
        isReminderOn=True,
        reminderDateTime=REMINDER,
    )
    assert differing(raw, raw | change) == [part]


def test_a_completion_on_another_day_is_named():
    done = read(status="completed", completedDateTime=shown("2026-12-02"))
    assert differing(done, done | {"completedDateTime": shown("2026-12-03")}) == ["completion date"]
    assert differing(done, done | {"completedDateTime": wall("2026-12-02T00:00:00")}) == []


@pytest.mark.parametrize(
    "other",
    [
        weekly("2026-12-05", "tuesday", "saturday", interval=2),
        weekly("2026-12-05", "saturday"),
        repeating(
            "2026-12-05", "weekly", daysOfWeek=["tuesday", "saturday"], firstDayOfWeek="monday"
        ),
        repeating("2026-12-05"),
        {"recurrence": None},
    ],
)
def test_another_rule_is_named(other):
    rule = returned(weekly("2026-12-05", "tuesday", "saturday")["recurrence"])
    raw = read(dueDateTime=shown("2026-12-05"), recurrence=rule)
    changed = raw | {"recurrence": other["recurrence"] and returned(other["recurrence"])}
    assert differing(raw, changed) == ["repetition"]


def test_a_rule_on_another_day_of_the_month_is_named():
    """rule_of leaves the day to the due date, so the two rules alone would look the same."""
    on_4 = returned(repeating("2026-12-04", "absoluteMonthly", dayOfMonth=4)["recurrence"])
    on_15 = returned(repeating("2026-12-04", "absoluteMonthly", dayOfMonth=15)["recurrence"])
    raw = read(dueDateTime=shown("2026-12-04"), recurrence=on_4)
    assert differing(raw, raw | {"recurrence": on_15}) == ["repetition"]


def test_what_only_looks_different_is_the_same():
    raw = read(
        body={"content": "line 1\nline 2", "contentType": "text"},
        categories=["Work", "Q4"],
        dueDateTime=shown("2026-12-05"),
        recurrence=returned(weekly("2026-12-05", "tuesday", "saturday")["recurrence"]),
    )
    rule = returned(weekly("2026-12-01", "saturday", "tuesday")["recurrence"])  # range, order
    same = raw | {
        "body": {"content": "line 1\r\nline 2\r\n", "contentType": "text"},
        "categories": ["Q4", "Work"],
        "dueDateTime": {
            "dateTime": "2026-12-05T00:00:00.0000000",
            "timeZone": "China Standard Time",
        },
        "recurrence": rule,
    }
    assert differing(raw, same) == []
    empty = read(body={"content": "", "contentType": "html"})
    assert differing(read(), empty) == []


def test_the_repetition_a_completed_task_still_carries_does_not_count():
    rule = returned(weekly("2026-12-04", "friday")["recurrence"])
    done = read(status="completed", completedDateTime=shown("2026-12-04"), recurrence=rule)
    assert differing(done, {key: value for key, value in done.items() if key != "recurrence"}) == []


def test_steps_count_in_their_order_and_links_in_any():
    steps = [{"displayName": "one", "isChecked": True}, {"displayName": "two", "isChecked": False}]
    links = [
        {
            "webUrl": "https://a.example",
            "displayName": "A",
            "applicationName": "",
            "externalId": None,
        },
        {
            "webUrl": "https://b.example",
            "displayName": "B",
            "applicationName": "Web",
            "externalId": "b",
        },
    ]
    original = kept(read(), steps, links)
    bare = [{"webUrl": "https://a.example", "displayName": "A", "applicationName": None}]
    assert copies.differences(original, kept(read(), steps, [links[1], *bare])) == []
    assert copies.differences(original, kept(read(), steps[::-1], links)) == ["steps"]
    unchecked = [steps[0] | {"isChecked": False}, steps[1]]
    assert copies.differences(original, kept(read(), unchecked, links)) == ["steps"]
    assert copies.differences(original, kept(read(), steps[:1], links)) == ["steps"]
    for key in ("webUrl", "displayName", "applicationName", "externalId"):
        other = [links[0], links[1] | {key: "other"}]
        assert copies.differences(original, kept(read(), steps, other)) == ["links"], key
    assert copies.differences(original, kept(read(), steps, links[:1])) == ["links"]
