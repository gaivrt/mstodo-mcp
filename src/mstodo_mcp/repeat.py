"""Repeat rules: the short forms an agent writes, and the patterns Graph holds for them."""

import re
from dataclasses import dataclass, replace
from datetime import date, timedelta

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
FORMS = (
    "daily, weekdays, weekly, monthly, yearly or 'every N days|weeks|months|years'; a weekly "
    "form may name its days: 'weekly on mon, thu', 'every 2 weeks on tuesday'"
)
_FORM = re.compile(
    r"(?:(daily|weekdays|weekly|monthly|yearly)|every(?: (\d+))? (day|week|month|year)s?)"
    r"(?: on (.+))?"
)
_KINDS = {  # the Graph pattern type of each word and unit
    "daily": "daily",
    "day": "daily",
    "weekdays": "weekly",
    "weekly": "weekly",
    "week": "weekly",
    "monthly": "absoluteMonthly",
    "month": "absoluteMonthly",
    "yearly": "absoluteYearly",
    "year": "absoluteYearly",
}
_UNITS = {"daily": "day", "weekly": "week", "absoluteMonthly": "month", "absoluteYearly": "year"}
_DAY_NAMES = {name: name for name in DAYS} | {name[:3]: name for name in DAYS}


@dataclass(frozen=True)
class Repeat:
    kind: str  # daily, weekly, absoluteMonthly or absoluteYearly
    interval: int = 1
    days: tuple[str, ...] = ()  # of a weekly rule, Monday first; none: the weekday of the due date
    week_start: str = "sunday"  # of a weekly rule: the day its weeks begin on


def parse_repeat(text: str) -> Repeat:
    """The rule that ``text`` states, in any case; a ValueError lists the accepted forms."""
    form = _FORM.fullmatch(" ".join(text.casefold().split()))
    if form:
        word, count, unit, named = form.groups()
        kind, interval = _KINDS[word or unit], int(count or 1)
        days = _days(named) if named else DAYS[:5] if word == "weekdays" else ()
        takes_days = kind == "weekly" and word != "weekdays"  # which names its own
        if interval and days is not None and (takes_days or not named):
            return Repeat(kind, interval, days)
    raise ValueError(f"Invalid repeat {text!r}. Use {FORMS}.")


def _days(named: str) -> tuple[str, ...] | None:
    """The days that ``named`` lists, Monday first; None when a word in it is not a day."""
    words = [word for word in re.split(r"[,\s]+", named) if word not in ("", "and")]
    if not words or any(word not in _DAY_NAMES for word in words):
        return None
    chosen = {_DAY_NAMES[word] for word in words}
    return tuple(day for day in DAYS if day in chosen)


def first_due(rule: Repeat, wanted: date) -> date:
    """The first day of ``rule`` on or after ``wanted``: that day, or the first named day."""
    ahead = (wanted + timedelta(days=offset) for offset in range(7))
    return next(day for day in ahead if not rule.days or DAYS[day.weekday()] in rule.days)


def pattern(rule: Repeat, due: date) -> dict:
    """The Graph recurrence pattern of ``rule`` for a task due on ``due``, in its smallest form."""
    said: dict = {"type": rule.kind, "interval": rule.interval}
    if rule.kind == "weekly":
        said |= {
            "daysOfWeek": list(rule.days) or [DAYS[due.weekday()]],
            "firstDayOfWeek": rule.week_start,
        }
    elif rule.kind != "daily":
        said["dayOfMonth"] = due.day
        if rule.kind == "absoluteYearly":
            said["month"] = due.month
    return said


def rule_of(recurrence: dict) -> Repeat | None:
    """The rule of a recurrence that Graph returned; None for one that pattern() cannot write.

    That is one which ends, or whose pattern is of another kind, such as the first Monday of
    every month. The day of the month and the month are left to the due date, as pattern() has it.
    """
    held, span = recurrence.get("pattern") or {}, recurrence.get("range") or {}
    kind = held.get("type")
    if kind not in _UNITS or span.get("type") != "noEnd":
        return None
    weekly = kind == "weekly"
    days = tuple(day for day in DAYS if weekly and day in (held.get("daysOfWeek") or ()))
    week_start = held.get("firstDayOfWeek") if weekly else None
    return Repeat(kind, held.get("interval") or 1, days, week_start or "sunday")


def carried(rule: Repeat) -> Repeat:
    """``rule`` for a task whose due date moves: a single named day only restated the old date."""
    return replace(rule, days=()) if len(rule.days) == 1 else rule


def as_input(rule: Repeat) -> str:
    """``rule`` in a form that parse_repeat reads back as the same rule.

    The day a week begins on has no word in these forms: read back, it is Sunday.
    """
    unit = _UNITS[rule.kind] if rule.interval == 1 else f"{rule.interval} {_UNITS[rule.kind]}s"
    days = ", ".join(day[:3] for day in rule.days)
    return f"every {unit} on {days}" if days else f"every {unit}"
