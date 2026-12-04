"""The follow-up run's wording on answers that only the real service may give.

Which request makes a repeating task due on the asked date is what the follow-up is there to
find out, and the fake gives each request the one answer Graph was seen to give. These tests
hand the functions that word the verdicts the answers of the first live run, and answers that
miss the asked date in either direction, so that no wording runs for the first time on a live
run.
"""

from datetime import date
from zoneinfo import ZoneInfo

import pytest
from probe_exp_repeat_changes import compared, copied, copy_of, kept
from probe_exp_repeat_rules import DAILY, about, lateness, rules, stored, wording
from probe_exp_repeat_steps import expanded, steps_told
from probe_report import compact
from test_live_probe_verdicts import at, refused, reply, session

D = date(2026, 12, 3)  # the day of fake_helpers.NOW in Shanghai, a Thursday
WINDOWS = "China Standard Time"
PACIFIC = "Pacific Standard Time"
LOS_ANGELES = ZoneInfo("America/Los_Angeles")
SENT = ("s1", "s2", "s3", "s4", "s5")
ASKED = "asked Thu 2026-12-03, got"
# A daily pattern as Graph returns it: every property filled in.
PATTERN = {
    "type": "daily",
    "interval": 1,
    "month": 0,
    "dayOfMonth": 0,
    "daysOfWeek": [],
    "firstDayOfWeek": "sunday",
    "index": "first",
}


def ranged(start: str, zone: str = "UTC") -> dict:
    """A range without an end as Graph returns it."""
    return {
        "type": "noEnd",
        "startDate": start,
        "endDate": "0001-01-01",
        "recurrenceTimeZone": zone,
        "numberOfOccurrences": 0,
    }


def task(due: dict | None, start: str = "2026-12-03", zone: str = "UTC", **more: object) -> dict:
    """A repeating task as Graph returns it; ``due`` is its dueDateTime."""
    return {
        "dueDateTime": due,
        "recurrence": {"pattern": PATTERN, "range": ranged(start, zone)},
    } | more


def step(name: str, second: int = 8, checked: bool = False) -> dict:
    """A step as Graph returns it in a collection."""
    stamp = {"checkedDateTime": "2026-12-03T19:32:12.7152287Z"} if checked else {}
    created = f"2026-12-03T19:32:{second:02d}Z"
    return {"displayName": name, "createdDateTime": created, "isChecked": checked} | stamp


@pytest.mark.parametrize(
    ("due", "verdict"),
    [
        (at("2026-12-02T16:00:00.0000000"), "as asked"),  # how Graph keeps midnight in Shanghai
        (at("2026-12-03T00:00:00.0000000", WINDOWS), "as asked"),
        (at("2026-12-03T00:00:00", "Asia/Shanghai"), "as asked"),
        (at("2026-12-03T16:00:00.0000000"), "1 day(s) late"),  # the first live run
        (at("2026-12-04T00:00:00.0000000", WINDOWS), "1 day(s) late"),
        (at("2026-12-09T16:00:00.0000000"), "7 day(s) late"),  # a weekly rule that passed D over
        (at("2027-01-02T16:00:00.0000000"), "31 day(s) late"),  # a monthly one
        (at("2027-12-02T16:00:00.0000000"), "365 day(s) late"),  # a yearly one
        (at("2026-12-01T16:00:00.0000000"), "1 day(s) early"),
        (at("2026-11-25T16:00:00.0000000"), "7 day(s) early"),
        (at("2026-12-03T00:00:00.0000000"), "as asked, at 08:00 instead of midnight"),
        (at("2026-12-03T17:30:00.0000000"), "1 day(s) late, at 01:30 instead of midnight"),
        (at("2026-12-01T17:30:00.0000000"), "1 day(s) early, at 01:30 instead of midnight"),
        (None, "no due date"),
        ("2026-12-03", "a due date the probe cannot read"),
        (at("2026-12-03T00:00:00", "Not/AZone"), "a due date the probe cannot read"),
    ],
)
def test_a_due_date_is_judged_as_a_calendar_date_in_the_users_zone(due, verdict):
    assert lateness(D, due, session()) == verdict


def test_the_wording_names_the_asked_date_and_the_one_that_came_back():
    s = session()
    late, early = at("2026-12-03T16:00:00.0000000"), at("2026-11-26T16:00:00.0000000")
    assert wording(D, late, s) == f"{ASKED} Fri 2026-12-04: 1 day(s) late"
    assert wording(D, at("2026-12-02T16:00:00.0000000"), s) == f"{ASKED} Thu 2026-12-03: as asked"
    assert wording(D, early, s) == f"{ASKED} Fri 2026-11-27: 6 day(s) early"
    assert wording(D, None, s) == f"{ASKED} null: no due date"
    unread = {"dateTime": "soon"}
    assert wording(D, unread, s) == f"{ASKED} {compact(unread)}: a due date the probe cannot read"


@pytest.mark.parametrize(
    ("due", "verdict"),
    [
        (at("2026-12-03T08:00:00.0000000"), "Thu 2026-12-03: as asked"),
        (at("2026-12-03T00:00:00.0000000", PACIFIC), "Thu 2026-12-03: as asked"),
        (at("2026-12-02T08:00:00.0000000"), "Wed 2026-12-02: 1 day(s) early"),
        (at("2026-12-02T00:00:00.0000000", PACIFIC), "Wed 2026-12-02: 1 day(s) early"),
        (at("2026-12-04T08:00:00.0000000"), "Fri 2026-12-04: 1 day(s) late"),
        (at("2026-12-04T00:00:00.0000000", PACIFIC), "Fri 2026-12-04: 1 day(s) late"),
        (
            at("2026-12-03T00:00:00.0000000"),
            "Wed 2026-12-02: 1 day(s) early, at 16:00 instead of midnight",
        ),
    ],
)
def test_west_of_utc_a_due_date_is_judged_in_the_zone_it_was_written_in(due, verdict):
    s = session()  # the user stays in Shanghai, as on the live run
    assert wording(D, due, s, LOS_ANGELES) == f"{ASKED} {verdict}"


@pytest.mark.parametrize(
    ("rule", "told"),
    [
        ({"range": ranged("2026-12-04")}, 'startDate 2026-12-04 (D+1), recurrenceTimeZone "UTC"'),
        (
            {"range": ranged("2026-12-03", WINDOWS)},
            'startDate 2026-12-03 (D), recurrenceTimeZone "China Standard Time"',
        ),
        (
            {"range": {"type": "noEnd", "startDate": "2026-12-02"}},
            "startDate 2026-12-02 (D-1), recurrenceTimeZone absent",
        ),
        (
            {"range": {"type": "noEnd", "startDate": "2026-12-10", "recurrenceTimeZone": None}},
            "startDate 2026-12-10 (D+7), recurrenceTimeZone null",
        ),
        ({"range": {"startDate": "soon"}}, 'startDate "soon", recurrenceTimeZone absent'),
        ({"range": {}}, "startDate null, recurrenceTimeZone absent"),
        (None, "no recurrence"),
        ({"pattern": DAILY}, f"recurrence {compact({'pattern': DAILY})}"),
    ],
)
def test_the_range_that_came_back_is_told_next_to_d(rule, told):
    assert stored({"recurrence": rule}, D) == told
    assert stored(reply(200, {"id": "one", "recurrence": rule}), D) == told


def test_d_is_an_occurrence_of_every_rule_the_follow_up_writes():
    written = rules(date(2026, 12, 5))  # a Saturday: the second weekday is in the week after
    weekly = {"type": "weekly", "interval": 1, "firstDayOfWeek": "sunday"}
    assert written == {
        "daily": {"type": "daily", "interval": 1},
        "every 2 days": {"type": "daily", "interval": 2},
        "weekly on 1 day": weekly | {"daysOfWeek": ["saturday"]},
        "weekly on 2 days": weekly | {"daysOfWeek": ["saturday", "monday"]},
        "monthly": {"type": "absoluteMonthly", "interval": 1, "dayOfMonth": 5},
        "yearly": {"type": "absoluteYearly", "interval": 1, "dayOfMonth": 5, "month": 12},
    }
    assert [about(name, pattern) for name, pattern in written.items()] == [
        "daily",
        "every 2 days",
        'weekly on 1 day (daysOfWeek ["saturday"])',
        'weekly on 2 days (daysOfWeek ["saturday","monday"])',
        "monthly (dayOfMonth 5)",
        "yearly (dayOfMonth 5, month 12)",
    ]


OPEN = "the task stays open, D+1 taken as asked: asked Fri 2026-12-04, got"
FROM_D = 'startDate 2026-12-03 (D), recurrenceTimeZone "UTC"'


@pytest.mark.parametrize(
    ("read", "told"),
    [
        (
            reply(200, task(at("2026-12-03T16:00:00.0000000"), status="notStarted")),
            f"{OPEN} Fri 2026-12-04: as asked; {FROM_D}",
        ),
        (  # the first live run: the task that was a day late moves on from there
            reply(200, task(at("2026-12-04T16:00:00.0000000"), "2026-12-04", status="notStarted")),
            f"{OPEN} Sat 2026-12-05: 1 day(s) late; "
            'startDate 2026-12-04 (D+1), recurrenceTimeZone "UTC"',
        ),
        (
            reply(200, task(at("2026-12-02T16:00:00.0000000"), status="notStarted")),
            f"{OPEN} Thu 2026-12-03: 1 day(s) early; {FROM_D}",
        ),
        (
            reply(200, task(at("2026-12-02T16:00:00.0000000"), status="completed")),
            "the task is completed itself; no next occurrence under its id",
        ),
        (
            refused(404, "ErrorItemNotFound"),
            "the task afterwards: not read (404 ErrorItemNotFound)",
        ),
    ],
)
def test_the_task_that_stays_open_after_a_completion_is_judged_against_d_plus_1(read, told):
    assert kept(read, session()) == told


def copy(**changed: object) -> dict:
    """The completed copy Graph adds when a repeating task is completed, as a listing shows it."""
    midnight = at("2026-12-02T16:00:00.0000000")
    made = task(midnight, id="copy", status="completed", completedDateTime=midnight)
    return made | changed


BOTH = f"due date: {ASKED} Thu 2026-12-03: as asked; completion date, D taken as asked: {ASKED}"


@pytest.mark.parametrize(
    ("listed", "told"),
    [
        ([copy()], f"{BOTH} Thu 2026-12-03: as asked; recurrence present: yes"),
        (  # the task itself is never taken for its copy
            [copy(id="one"), copy(recurrence=None)],
            f"{BOTH} Thu 2026-12-03: as asked; recurrence present: no",
        ),
        (
            [copy(dueDateTime=at("2026-12-03T16:00:00.0000000"))],
            f"due date: {ASKED} Fri 2026-12-04: 1 day(s) late; completion date, D taken as asked: "
            f"{ASKED} Thu 2026-12-03: as asked; recurrence present: yes",
        ),
        (
            [copy(completedDateTime=at("2026-12-03T00:00:00.0000000"))],
            f"{BOTH} Thu 2026-12-03: as asked, at 08:00 instead of midnight; "
            "recurrence present: yes",
        ),
        (
            [copy(completedDateTime=at("2026-12-01T16:00:00.0000000"))],
            f"{BOTH} Wed 2026-12-02: 1 day(s) early; recurrence present: yes",
        ),
        ([copy(id="one")], "0 completed task(s) with another id in the list"),
        ([], "0 completed task(s) with another id in the list"),
        ([copy(), copy(id="copy 2")], "2 completed task(s) with another id in the list"),
    ],
)
def test_the_completed_copy_is_judged_against_d(listed, told):
    assert copied(reply(200, {"value": listed}), "one", session()) == told


def test_a_listing_of_the_completed_tasks_that_was_rejected_is_told_so():
    rejected = refused(400, "invalidRequest")
    assert copied(rejected, "one", session()) == "not read (400 invalidRequest)"


def test_a_copy_takes_the_due_date_just_read_as_local_midnight_and_the_rule_as_returned():
    s = session()
    read = reply(200, task(at("2026-12-03T16:00:00.0000000")))  # due on Friday here, started on D
    assert copy_of("copy daily", read, s) == {
        "title": "copy daily",
        "dueDateTime": at("2026-12-04T00:00:00", WINDOWS),
        "recurrence": {"pattern": PATTERN, "range": ranged("2026-12-04", WINDOWS)},
    }
    local = reply(200, task(at("2026-12-03T00:00:00.0000000", WINDOWS), "2026-12-04", WINDOWS))
    assert copy_of("copy", local, s)["recurrence"]["range"] == ranged("2026-12-03", WINDOWS)
    assert copy_of("copy", local, s)["dueDateTime"] == at("2026-12-03T00:00:00", WINDOWS)


@pytest.mark.parametrize(
    "read",
    [
        task(None),
        task(at("2026-12-03T16:00:00.0000000")) | {"recurrence": None},
        task(at("2026-12-03T16:00:00.0000000")) | {"recurrence": {"pattern": PATTERN}},
        task(at("2026-12-03T16:00:00", "Not/AZone")),
        {"error": {"code": "ErrorItemNotFound", "message": "Gone."}},
    ],
)
def test_no_copy_is_made_of_a_task_without_a_readable_due_date_or_without_a_range(read):
    assert copy_of("copy", reply(200, read), session()) is None


ORIGINAL = "due date, the original's taken as asked: asked Fri 2026-12-04, got"


@pytest.mark.parametrize(
    ("made", "told"),
    [
        (
            task(at("2026-12-03T16:00:00.0000000"), "2026-12-04"),
            f"{ORIGINAL} Fri 2026-12-04: as asked; startDate 2026-12-04 (D+1), "
            'recurrenceTimeZone "UTC"; pattern equal to the original\'s: yes',
        ),
        (  # shifted once more, as the round trip of the first live run was
            task(at("2026-12-05T00:00:00.0000000", WINDOWS), "2026-12-05", WINDOWS),
            f"{ORIGINAL} Sat 2026-12-05: 1 day(s) late; startDate 2026-12-05 (D+2), "
            'recurrenceTimeZone "China Standard Time"; pattern equal to the original\'s: yes',
        ),
        (
            task(at("2026-12-03T16:00:00.0000000")) | {"recurrence": None},
            f"{ORIGINAL} Fri 2026-12-04: as asked; no recurrence; pattern equal to the original's: "
            f"NO (the original's {compact(PATTERN)}, the copy's null)",
        ),
    ],
)
def test_a_copy_is_compared_with_its_original_by_due_date_and_pattern(made, told):
    original = reply(200, task(at("2026-12-03T16:00:00.0000000")))
    assert compared(original, reply(200, made), session()) == told


def test_a_copy_that_repeats_by_another_pattern_is_told_with_both_patterns():
    due = at("2026-12-03T16:00:00.0000000")
    two_days = PATTERN | {"type": "weekly", "daysOfWeek": ["friday", "sunday"]}
    one_day = two_days | {"daysOfWeek": ["friday"]}
    original = reply(200, {"dueDateTime": due, "recurrence": {"pattern": two_days}})
    made = reply(201, {"dueDateTime": due, "recurrence": {"pattern": one_day}})
    assert compared(original, made, session()).endswith(
        f"; pattern equal to the original's: NO (the original's {compact(two_days)}, "
        f"the copy's {compact(one_day)})"
    )


def test_the_steps_given_inline_are_told_by_order_stamps_and_the_checked_one():
    as_sent = [step(name, checked=name == "s3") for name in SENT]
    assert steps_told(as_sent) == [
        'order of the steps given inline: returned as ["s1","s2","s3","s4","s5"] (the order sent)',
        "createdDateTime values of the steps given inline distinct: no (1 value(s) for 5 step(s))",
        'the step sent with isChecked true (s3): isChecked true, checkedDateTime "2026-12-03T19:32:'
        '12.7152287Z"; steps returned as checked: ["s3"]',
    ]
    backwards = [step(name, second) for second, name in enumerate(reversed(SENT))]
    assert steps_told(backwards) == [
        'order of the steps given inline: returned as ["s5","s4","s3","s2","s1"] '
        "(the REVERSE of the order sent)",
        "createdDateTime values of the steps given inline distinct: yes (5 value(s) for 5 step(s))",
        "the step sent with isChecked true (s3): isChecked false, checkedDateTime null; "
        "steps returned as checked: []",
    ]
    others = [step("s2", 0, checked=True), step("s1", 0, checked=True), step("s5", 1, True)]
    assert steps_told(others) == [
        'order of the steps given inline: returned as ["s2","s1","s5"] (another order)',
        "createdDateTime values of the steps given inline distinct: no (2 value(s) for 3 step(s))",
        "the step sent with isChecked true (s3): not among the returned steps; "
        'steps returned as checked: ["s2","s1","s5"]',
    ]
    assert steps_told([]) == ["the steps given inline: none came back, the collection is empty"]


def test_an_expanded_task_is_told_by_its_collections_and_the_order_of_its_steps():
    steps = [step(name) for name in SENT]
    both = {"id": "one", "checklistItems": steps[::-1], "linkedResources": [{"id": "x"}]}
    assert expanded(reply(200, both), SENT) == (
        'checklistItems 5 item(s), returned as ["s5","s4","s3","s2","s1"] '
        "(the REVERSE of the order sent); linkedResources 1 item(s); attachments absent"
    )
    two = reply(200, {"id": "one", "checklistItems": steps[:2]})
    assert expanded(two, SENT[:2]) == (
        'checklistItems 2 item(s), returned as ["s1","s2"] (the order sent); '
        "linkedResources absent; attachments absent"
    )
    files = reply(200, {"id": "one", "attachments": []})
    told = "checklistItems absent; linkedResources absent; attachments 0 item(s)"
    assert expanded(files, SENT) == told
    empty = reply(200, {"id": "one", "checklistItems": [], "linkedResources": "?"})
    told = 'checklistItems 0 item(s); linkedResources "?"; attachments absent'
    assert expanded(empty, SENT) == told
