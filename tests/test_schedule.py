"""The due date and the repetition of a task: what a write sends for the two, without a server."""

from datetime import date
from zoneinfo import ZoneInfo

import pytest
from fake_helpers import kept
from server_harness import SHANGHAI, TODAY, make_task, repeating, wall

from mstodo_mcp import schedule
from mstodo_mcp.items import NewTask, TaskUpdate
from mstodo_mcp.model import Task
from mstodo_mcp.repeat import DAYS


def new(zone: ZoneInfo = SHANGHAI, **fields) -> schedule.Wanted:
    return schedule.new(NewTask(**({"title": "Task"} | fields)), zone, TODAY)


def change(old: Task | None = None, **fields) -> schedule.Wanted | None:
    return schedule.change(TaskUpdate(task="hcjj4", **fields), SHANGHAI, TODAY, old)


def weekly(day: str, *days: str, **more) -> dict:
    """What is written for a task due on ``day`` that repeats every week on ``days``."""
    return repeating(day, "weekly", daysOfWeek=list(days), firstDayOfWeek="sunday", **more)


def task(due: str | None = None, kind: str | None = None, **more) -> Task:
    """A task as it was read: due on ``due`` and, with a ``kind``, repeating as Graph returns it."""
    status = more.pop("status", "notStarted")
    recurrence = kept(kind, due, **more) if kind else None
    return make_task(due=due and date.fromisoformat(due), recurrence=recurrence, status=status)


# --- a new task --------------------------------------------------------------------------


def test_a_new_task_is_sent_only_what_it_was_given():
    assert new() == schedule.Wanted(None, None, {})
    assert new(due="none", repeat=" NONE ") == schedule.Wanted(None, None, {})
    assert new(due="tomorrow").fields == {"dueDateTime": wall("2026-12-05")}


def test_the_one_shape_of_a_recurrence_written_out():
    """Its due date with it, and a range from that date in the very zone the date is written in."""
    assert new(due="2026-12-10", repeat="monthly").fields == {
        "dueDateTime": {"dateTime": "2026-12-10T00:00:00", "timeZone": "China Standard Time"},
        "recurrence": {
            "pattern": {"type": "absoluteMonthly", "interval": 1, "dayOfMonth": 10},
            "range": {
                "type": "noEnd",
                "startDate": "2026-12-10",
                "recurrenceTimeZone": "China Standard Time",
            },
        },
    }


@pytest.mark.parametrize(
    ("repeat", "kind", "rest"),
    [
        ("daily", "daily", {}),
        ("every 2 days", "daily", {"interval": 2}),
        ("weekly", "weekly", {"daysOfWeek": ["friday"], "firstDayOfWeek": "sunday"}),
        (
            "weekly on tue, fri",
            "weekly",
            {"daysOfWeek": ["tuesday", "friday"], "firstDayOfWeek": "sunday"},
        ),
        ("weekdays", "weekly", {"daysOfWeek": list(DAYS[:5]), "firstDayOfWeek": "sunday"}),
        ("monthly", "absoluteMonthly", {"dayOfMonth": 4}),
        ("yearly", "absoluteYearly", {"dayOfMonth": 4, "month": 12}),
    ],
)
def test_every_rule_goes_out_in_that_shape(repeat, kind, rest):
    wanted = new(due="2026-12-04", repeat=repeat)
    assert wanted.fields == repeating("2026-12-04", kind, **rest)
    assert (wanted.due, wanted.clear, wanted.moved) == (TODAY, False, False)
    assert new(repeat=repeat) == wanted  # without a due date: today, a day of each of these rules


@pytest.mark.parametrize(
    ("zone", "name"),
    [("America/New_York", "Eastern Standard Time"), ("Antarctica/Troll", "Antarctica/Troll")],
)
def test_the_range_names_the_zone_as_the_due_date_does(zone, name):
    """A zone without a Windows name is written by its IANA key, in both places."""
    assert new(ZoneInfo(zone), due="2026-12-10", repeat="daily").fields == repeating(
        "2026-12-10", zone=name
    )


@pytest.mark.parametrize(
    ("due", "repeat", "first", "moved"),
    [
        ("2026-12-04", "weekly on mon, thu", "2026-12-07", True),  # a Friday
        ("2026-12-08", "weekly on mon, thu", "2026-12-10", True),
        ("2026-12-07", "weekly on mon, thu", "2026-12-07", False),
        ("2026-12-05", "weekdays", "2026-12-07", True),
        ("2026-12-05", "weekly", "2026-12-05", False),  # names no day: the weekday of the date
        ("2026-12-31", "monthly", "2026-12-31", False),
        (None, "weekly on mon, thu", "2026-12-07", False),  # from today: no date given was moved
        ("none", "every 2 weeks on sun", "2026-12-06", False),
    ],
)
def test_a_task_is_due_on_the_first_day_of_its_rule(due, repeat, first, moved):
    wanted = new(due=due, repeat=repeat)
    assert (wanted.due, wanted.moved) == (date.fromisoformat(first), moved)
    assert wanted.fields["dueDateTime"] == wall(first)
    assert wanted.fields["recurrence"]["range"]["startDate"] == first


@pytest.mark.parametrize(
    ("fields", "why"),
    [
        ({"due": "soon"}, "Invalid date 'soon'. Use YYYY-MM-DD, "),
        ({"due": ""}, "Invalid date ''. Use "),
        ({"due": "2026-02-30"}, "Invalid date '2026-02-30'. Use "),
        ({"repeat": "sometimes"}, "Invalid repeat 'sometimes'. Use daily, "),
    ],
)
def test_a_new_task_that_states_them_wrongly_says_why(fields, why):
    with pytest.raises(ValueError) as refused:
        new(**fields)
    assert str(refused.value).startswith(why)


# --- a change: what is sent --------------------------------------------------------------

DENTIST = task("2026-12-04")  # due today, a Friday
PASSPORT = task()  # no due date
VEG = task("2026-12-04", "weekly", daysOfWeek=["friday"])
EXPENSE = task("2026-12-02", "weekly", daysOfWeek=["monday", "wednesday"])  # due on the Wednesday
ROWS = [  # the task as read, what the item gives, whether both are cleared first, the last request
    # The due date and the rule it already has: nothing.
    (DENTIST, {"due": "today"}, False, {}),
    (DENTIST, {"repeat": "none"}, False, {}),
    (DENTIST, {"due": "2026-12-04", "repeat": "none"}, False, {}),
    (PASSPORT, {"due": "none"}, False, {}),
    (VEG, {"due": "2026-12-04"}, False, {}),
    (VEG, {"repeat": "weekly"}, False, {}),
    (VEG, {"due": "today", "repeat": "Every week on Friday"}, False, {}),
    (EXPENSE, {"repeat": "weekly on wed, mon"}, False, {}),
    (EXPENSE, {"due": "2026-12-01"}, False, {}),  # a Tuesday: its first day is the one it has
    # A task that does not repeat, and is not to.
    (DENTIST, {"due": "+3d"}, False, {"dueDateTime": wall("2026-12-07")}),
    (DENTIST, {"due": "none"}, False, {"dueDateTime": None}),
    (DENTIST, {"due": "none", "repeat": "none"}, False, {"dueDateTime": None}),
    (PASSPORT, {"due": "tomorrow", "repeat": "none"}, False, {"dueDateTime": wall("2026-12-05")}),
    # A rule for a task that does not repeat, without a due date or with the wanted one.
    (PASSPORT, {"repeat": "daily"}, False, repeating("2026-12-04")),
    (
        PASSPORT,
        {"due": "2026-12-10", "repeat": "monthly"},
        False,
        repeating("2026-12-10", "absoluteMonthly", dayOfMonth=10),
    ),
    (DENTIST, {"repeat": "weekly"}, False, weekly("2026-12-04", "friday")),
    (
        DENTIST,
        {"due": "today", "repeat": "every 2 days"},
        False,
        repeating("2026-12-04", interval=2),
    ),
    # A rule for a task that does not repeat and has another due date.
    (
        DENTIST,
        {"due": "2026-12-10", "repeat": "monthly"},
        True,
        repeating("2026-12-10", "absoluteMonthly", dayOfMonth=10),
    ),
    (DENTIST, {"repeat": "weekly on mon"}, True, weekly("2026-12-07", "monday")),
    # The end of a repetition.
    (VEG, {"repeat": "none"}, False, {"recurrence": None}),
    (VEG, {"due": "today", "repeat": "none"}, False, {"recurrence": None}),
    (VEG, {"due": "none", "repeat": "none"}, False, {"dueDateTime": None}),
    (VEG, {"due": "2026-12-09", "repeat": "none"}, True, {"dueDateTime": wall("2026-12-09")}),
    # A rule for a task that repeats: a new one, or its own with a new due date.
    (VEG, {"repeat": "daily"}, True, repeating("2026-12-04")),
    (VEG, {"repeat": "weekly on mon"}, True, weekly("2026-12-07", "monday")),
    (VEG, {"due": "2026-12-09"}, True, weekly("2026-12-09", "wednesday")),
    (VEG, {"due": "2026-12-11", "repeat": "weekly"}, True, weekly("2026-12-11", "friday")),
    (
        VEG,
        {"due": "2026-12-11", "repeat": "every 2 weeks"},
        True,
        weekly("2026-12-11", "friday", interval=2),
    ),
]


@pytest.mark.parametrize(("old", "fields", "clear", "sent"), ROWS)
def test_a_change_is_sent_as_the_task_it_meets_allows(old, fields, clear, sent):
    wanted = change(old, **fields)
    assert (wanted.clear, wanted.fields) == (clear, sent)


@pytest.mark.parametrize(("old", "fields", "clear", "sent"), ROWS)
def test_no_change_is_sent_in_a_shape_that_graph_takes_wrongly(old, fields, clear, sent):
    if sent.get("recurrence"):  # never without its due date, never in another zone than it
        assert sent["recurrence"]["range"]["recurrenceTimeZone"] == sent["dueDateTime"]["timeZone"]
    if sent.get("dueDateTime"):  # never onto a task that repeats at that moment
        assert clear or not old.recurrence
    if "recurrence" in sent and sent["recurrence"] is None:  # never where nothing repeats
        assert old.recurrence and not clear
    assert not clear or sent  # the clear is never the last request


def test_the_due_date_given_or_held_moves_to_the_first_day_of_the_rule():
    monday = date(2026, 12, 7)
    for old, fields in (
        (DENTIST, {"repeat": "weekly on mon"}),  # held
        (PASSPORT, {"due": "2026-12-05", "repeat": "weekly on mon"}),  # given
        (VEG, {"repeat": "weekly on mon, tue"}),
        (EXPENSE, {"due": "2026-12-03"}),  # its own days, Monday and Wednesday, stay
    ):
        wanted = change(old, **fields)
        assert (wanted.due, wanted.moved) == (monday, True), fields
    assert change(EXPENSE, due="2026-12-01").moved  # to the Wednesday it is due on: so it is said
    # Not moved: a day of the rule, or today where neither the item nor the task has a date.
    for old, fields in (
        (PASSPORT, {"repeat": "weekly on mon"}),
        (DENTIST, {"repeat": "weekly on fri"}),
        (VEG, {"due": "2026-12-09"}),
        (DENTIST, {"due": "2026-12-09"}),
    ):
        assert not change(old, **fields).moved, fields


# --- a change: the rule a task keeps -----------------------------------------------------


@pytest.mark.parametrize(
    ("old", "due", "sent"),
    [
        (
            task("2026-12-04", "daily", interval=2),
            "2026-12-09",
            repeating("2026-12-09", interval=2),
        ),
        (  # one named day only said which weekday the old date was: it follows the new one
            task("2026-12-04", "weekly", interval=3, daysOfWeek=["friday"]),
            "2026-12-09",
            weekly("2026-12-09", "wednesday", interval=3),
        ),
        (  # several days stay, and so does the day the weeks begin on: due on the first of them
            task(
                "2026-12-07",
                "weekly",
                interval=2,
                daysOfWeek=["thursday", "monday"],
                firstDayOfWeek="monday",
            ),
            "2026-12-08",
            repeating(
                "2026-12-10",
                "weekly",
                interval=2,
                daysOfWeek=["monday", "thursday"],
                firstDayOfWeek="monday",
            ),
        ),
        (
            task("2026-12-04", "absoluteMonthly", interval=6, dayOfMonth=4),
            "2026-12-15",
            repeating("2026-12-15", "absoluteMonthly", interval=6, dayOfMonth=15),
        ),
        (
            task("2026-12-04", "absoluteYearly", dayOfMonth=4, month=12),
            "2027-01-15",
            repeating("2027-01-15", "absoluteYearly", dayOfMonth=15, month=1),
        ),
    ],
)
def test_a_new_due_date_alone_keeps_the_rule_of_a_task_that_repeats(old, due, sent):
    wanted = change(old, due=due)
    assert (wanted.clear, wanted.fields) == (True, sent)


FIRST_MONDAY = task("2026-12-07", "relativeMonthly", daysOfWeek=["monday"])
UNTIL = task("2026-12-04", "daily")
UNTIL.recurrence["range"]["type"] = "endDate"  # a daily rule that ends: not one this server writes


@pytest.mark.parametrize("old", [FIRST_MONDAY, UNTIL])
def test_a_repetition_this_server_does_not_write_is_replaced_or_ended_but_not_rewritten(old):
    with pytest.raises(ValueError) as refused:
        change(old, due="2026-12-20")
    assert str(refused.value) == schedule.NOT_REWRITTEN
    own = old.due.isoformat()
    assert change(old, due=own) == schedule.Wanted(old.due, None, {})  # nothing to rewrite
    assert change(old, due="2026-12-20", repeat="daily").fields == repeating("2026-12-20")
    replaced = change(old, repeat="daily")  # also where the pattern is daily: this one ends
    assert (replaced.clear, replaced.fields) == (True, repeating(own))
    assert change(old, repeat="none").fields == {"recurrence": None}
    assert change(old, due="none", repeat="none").fields == {"dueDateTime": None}
    moved = change(old, due="2026-12-20", repeat="none")
    assert (moved.clear, moved.fields) == (True, {"dueDateTime": wall("2026-12-20")})


# --- a change: what is refused -----------------------------------------------------------

DONE = task("2026-12-04", status="completed")
DONE_VEG = task("2026-12-04", "weekly", daysOfWeek=["friday"], status="completed")


@pytest.mark.parametrize(
    ("old", "fields", "why"),
    [
        (None, {"due": "none", "repeat": "weekly"}, schedule.NO_DATE),
        (None, {"repeat": "daily", "status": "completed"}, schedule.STATUS_APART),
        (None, {"due": "tomorrow", "repeat": "daily", "status": "deferred"}, schedule.STATUS_APART),
        (None, {"due": ""}, "Invalid date ''."),
        (None, {"due": "friday"}, "Invalid date 'friday'."),
        (None, {"repeat": "fortnightly"}, "Invalid repeat 'fortnightly'."),
        (VEG, {"due": "none"}, schedule.NEEDS_DUE),
        (VEG, {"due": " None ", "title": "Later"}, schedule.NEEDS_DUE),
        (VEG, {"due": "2026-12-09", "status": "in progress"}, schedule.STATUS_APART),
        (VEG, {"due": "today", "status": "completed"}, schedule.STATUS_APART),
        (VEG, {"repeat": "none", "status": "completed"}, schedule.STATUS_APART),
        (DONE_VEG, {"due": "2026-12-09"}, schedule.COMPLETED),
        (DONE_VEG, {"repeat": "none"}, schedule.COMPLETED),
        (DONE, {"repeat": "weekly"}, schedule.COMPLETED),
    ],
)
def test_a_change_that_cannot_work_is_refused(old, fields, why):
    with pytest.raises(ValueError) as refused:
        change(old, **fields)
    assert str(refused.value).startswith(why)


def test_the_refusals_say_the_way_out():
    assert schedule.NEEDS_DUE == (
        'A repeating task needs a due date; repeat: "none" in the same item clears both.'
    )
    assert schedule.NO_DATE == "A repeating task needs a due date: give due a date or leave it out."
    assert schedule.STATUS_APART == (
        "status is not changed in the same item as the repetition of a task, or as the due date "
        "of a task that repeats: send this item without status first, then change the status in "
        "a call of its own (complete_tasks, or update_tasks with status alone)."
    )
    assert schedule.COMPLETED == (
        "This task is completed, and this server changes neither the repetition of a completed "
        "task nor the due date of one that repeats: reopen it in a call of its own "
        "(complete_tasks with reopen), then send this item again."
    )
    assert schedule.NOT_REWRITTEN == (
        "This server cannot rewrite the repetition of this task, which a new due date needs: it "
        "ends, or follows a pattern such as the first Monday of every month. Give repeat "
        "together with due to replace the repetition, or change the due date in the To Do app."
    )


def test_where_no_repetition_is_involved_the_status_may_change_with_the_due_date():
    assert change(DENTIST, due="tomorrow", status="completed").fields == {
        "dueDateTime": wall("2026-12-05")
    }
    assert change(DONE, due="tomorrow").fields == {"dueDateTime": wall("2026-12-05")}
    assert change(DONE, due="none", repeat="none").fields == {"dueDateTime": None}


def test_an_item_that_gives_neither_asks_for_nothing_and_one_is_checked_before_its_task_is_read():
    assert change(VEG, title="Veg box", status="completed") is None
    assert change(None, due="tomorrow") is None  # in order, as far as that shows without the task
    assert change(None, due="none") is None
    assert change(None, repeat="weekly on mon") is None
