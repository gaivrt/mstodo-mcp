"""Repeat rules: the forms an agent may write, the first due date, and the patterns of Graph."""

from datetime import date

import pytest
from fake_helpers import kept

from mstodo_mcp.repeat import (
    Repeat,
    as_input,
    carried,
    first_due,
    parse_repeat,
    pattern,
    rule_of,
)

FRIDAY = date(2026, 12, 4)
SATURDAY = date(2026, 12, 5)
MONDAY_TO_FRIDAY = ("monday", "tuesday", "wednesday", "thursday", "friday")


@pytest.mark.parametrize(
    ("text", "rule"),
    [
        ("daily", Repeat("daily")),
        ("every day", Repeat("daily")),
        ("every 3 days", Repeat("daily", 3)),
        ("weekly", Repeat("weekly")),
        ("every week", Repeat("weekly")),
        ("every 1 week", Repeat("weekly")),
        ("every 2 weeks", Repeat("weekly", 2)),
        ("weekdays", Repeat("weekly", 1, MONDAY_TO_FRIDAY)),
        ("monthly", Repeat("absoluteMonthly")),
        ("every month", Repeat("absoluteMonthly")),
        ("every 6 months", Repeat("absoluteMonthly", 6)),
        ("yearly", Repeat("absoluteYearly")),
        ("every year", Repeat("absoluteYearly")),
        ("every 2 years", Repeat("absoluteYearly", 2)),
        ("weekly on mon, thu", Repeat("weekly", 1, ("monday", "thursday"))),
        ("every 2 weeks on tuesday", Repeat("weekly", 2, ("tuesday",))),
        ("every week on sat and sun", Repeat("weekly", 1, ("saturday", "sunday"))),
        ("weekly on friday monday,wed", Repeat("weekly", 1, ("monday", "wednesday", "friday"))),
        ("weekly on mon, monday", Repeat("weekly", 1, ("monday",))),
        ("  Every  2   WEEKS on Tue  ", Repeat("weekly", 2, ("tuesday",))),
        ("Weekdays", Repeat("weekly", 1, MONDAY_TO_FRIDAY)),
    ],
)
def test_every_accepted_form_states_a_rule(text, rule):
    assert parse_repeat(text) == rule


@pytest.mark.parametrize(
    "text",
    [
        "",
        "none",
        "sometimes",
        "every",
        "every 0 days",
        "every -1 days",
        "every 1.5 weeks",
        "every two weeks",
        "every 2 fortnights",
        "biweekly",
        "weekly mon",
        "weekly on",
        "weekly on and",
        "weekly on funday",
        "weekly on mon, tues",
        "daily on mon",
        "every day on mon",
        "monthly on mon",
        "yearly on the 1st",
        "weekdays on mon",
        "weekly on mon until june",
    ],
)
def test_anything_else_is_rejected_with_the_accepted_forms(text):
    with pytest.raises(ValueError) as rejected:
        parse_repeat(text)
    message = str(rejected.value)
    assert message.startswith(f"Invalid repeat {text!r}. Use daily, weekdays, weekly, monthly, ")
    assert "'every N days|weeks|months|years'" in message
    assert "'weekly on mon, thu'" in message


@pytest.mark.parametrize(
    ("text", "today", "due"),
    [
        ("daily", FRIDAY, FRIDAY),
        ("every 2 weeks", FRIDAY, FRIDAY),
        ("monthly", FRIDAY, FRIDAY),
        ("yearly", FRIDAY, FRIDAY),
        ("weekly on fri", FRIDAY, FRIDAY),  # today counts
        ("weekly on mon, thu", FRIDAY, date(2026, 12, 7)),
        ("every 2 weeks on sun", FRIDAY, date(2026, 12, 6)),
        ("weekly on thu", FRIDAY, date(2026, 12, 10)),
        ("weekdays", FRIDAY, FRIDAY),
        ("weekdays", SATURDAY, date(2026, 12, 7)),
    ],
)
def test_a_rule_is_first_due_on_the_day_wanted_or_on_its_first_named_day_after(text, today, due):
    assert first_due(parse_repeat(text), today) == due


@pytest.mark.parametrize(
    ("text", "due", "written"),
    [
        ("every 3 days", FRIDAY, {"type": "daily", "interval": 3}),
        (
            "weekly",  # no day named: the weekday of the due date
            FRIDAY,
            {"type": "weekly", "interval": 1, "daysOfWeek": ["friday"], "firstDayOfWeek": "sunday"},
        ),
        (
            "every 2 weeks on thu, mon",
            FRIDAY,
            {
                "type": "weekly",
                "interval": 2,
                "daysOfWeek": ["monday", "thursday"],
                "firstDayOfWeek": "sunday",
            },
        ),
        (
            "weekdays",
            SATURDAY,
            {
                "type": "weekly",
                "interval": 1,
                "daysOfWeek": list(MONDAY_TO_FRIDAY),
                "firstDayOfWeek": "sunday",
            },
        ),
        (
            "monthly",
            date(2026, 12, 31),
            {"type": "absoluteMonthly", "interval": 1, "dayOfMonth": 31},
        ),
        (
            "every 2 years",
            date(2028, 2, 29),
            {"type": "absoluteYearly", "interval": 2, "dayOfMonth": 29, "month": 2},
        ),
    ],
)
def test_graph_gets_the_smallest_pattern_that_says_the_rule_for_a_due_date(text, due, written):
    assert pattern(parse_repeat(text), due) == written


# --- the rule of a task that repeats already ---------------------------------------------


def returned(kind: str, interval: int = 1, **named) -> dict:
    """A recurrence without an end as Graph returns it: every key of the pattern filled in."""
    return kept(kind, "2026-12-04", interval=interval, **named)


def ending(kind: str, how: str) -> dict:
    """A recurrence whose range is not endless: it ends on a date or after so many times."""
    recurrence = returned(kind)
    return recurrence | {"range": recurrence["range"] | {"type": how}}


@pytest.mark.parametrize(
    ("recurrence", "rule"),
    [
        (returned("daily"), Repeat("daily")),
        (returned("daily", 3), Repeat("daily", 3)),
        (returned("weekly", 2, daysOfWeek=["friday"]), Repeat("weekly", 2, ("friday",))),
        (  # the days Monday first, whatever their order; the first day of the week as it is
            returned("weekly", daysOfWeek=["thursday", "monday"], firstDayOfWeek="monday"),
            Repeat("weekly", 1, ("monday", "thursday"), "monday"),
        ),
        (returned("absoluteMonthly", 6, dayOfMonth=31), Repeat("absoluteMonthly", 6)),
        (returned("absoluteYearly", month=2, dayOfMonth=29), Repeat("absoluteYearly")),
        (  # as this server writes it: nothing filled in
            {"pattern": {"type": "daily", "interval": 2}, "range": {"type": "noEnd"}},
            Repeat("daily", 2),
        ),
    ],
)
def test_the_rule_of_a_task_is_read_from_its_recurrence(recurrence, rule):
    assert rule_of(recurrence) == rule


@pytest.mark.parametrize(
    "recurrence",
    [
        returned("relativeMonthly", daysOfWeek=["monday"]),  # the first Monday of the month
        returned("relativeYearly", daysOfWeek=["friday"], index="last", month=11),
        ending("daily", "endDate"),
        ending("weekly", "numbered"),
        {"pattern": returned("daily")["pattern"]},
    ],
)
def test_a_recurrence_this_server_does_not_write_has_no_rule(recurrence):
    assert rule_of(recurrence) is None


def test_a_rule_carried_to_a_new_due_date_keeps_all_but_a_single_weekday():
    """One named day only said which weekday the old due date was: it follows the new date."""
    assert carried(Repeat("weekly", 2, ("friday",), "monday")) == Repeat("weekly", 2, (), "monday")
    for rule in (
        Repeat("weekly", 1, ("monday", "thursday")),
        Repeat("weekly", 3),
        Repeat("daily", 2),
        Repeat("absoluteMonthly"),
        Repeat("absoluteYearly", 2),
    ):
        assert carried(rule) == rule


@pytest.mark.parametrize(
    ("rule", "text"),
    [
        (Repeat("daily"), "every day"),
        (Repeat("daily", 3), "every 3 days"),
        (Repeat("weekly"), "every week"),
        (Repeat("weekly", 2, ("monday", "thursday")), "every 2 weeks on mon, thu"),
        (Repeat("weekly", 1, MONDAY_TO_FRIDAY), "every week on mon, tue, wed, thu, fri"),
        (Repeat("absoluteMonthly"), "every month"),
        (Repeat("absoluteMonthly", 6), "every 6 months"),
        (Repeat("absoluteYearly"), "every year"),
        (Repeat("absoluteYearly", 2), "every 2 years"),
    ],
)
def test_a_rule_is_worded_in_a_form_that_reads_back_as_the_same_rule(rule, text):
    assert as_input(rule) == text
    assert parse_repeat(text) == rule


def test_the_first_day_of_the_week_goes_into_the_pattern_and_not_into_the_words():
    rule = Repeat("weekly", 2, ("monday", "thursday"), "monday")
    assert pattern(rule, FRIDAY)["firstDayOfWeek"] == "monday"
    assert as_input(rule) == "every 2 weeks on mon, thu"
