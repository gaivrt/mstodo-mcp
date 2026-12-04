"""How the fake Graph service works out a repeating task, as real Graph was seen to.

Two runs against the real service (zone China Standard Time, and one task written in Pacific
Standard Time) gave the answers below. No documentation says so; this is the model that fits
every one of them:

- Graph takes ``range.startDate`` as midnight in ``range.recurrenceTimeZone``, and as midnight
  UTC when the range names no zone.
- A daily rule occurs at the midnights, in the zone of the due date, of startDate,
  startDate + interval and so on. The task becomes due on the first of them at or after that
  instant: east of UTC a day (or an interval) late, unless the range names the zone.
- Any other rule makes the task due on the first day it names on or after startDate, as a
  calendar date.
- startDate comes back as the day the task became due on. Of a ``dueDateTime`` sent with a
  recurrence only the zone counts, not the date.
"""

from calendar import monthrange
from datetime import date, datetime, time, timedelta, tzinfo

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
PERIOD_DAYS = {"daily": 1, "weekly": 7}  # how far one interval of a pattern moves the due date
PERIOD_MONTHS = {"absoluteMonthly": 1, "absoluteYearly": 12}
# What a returned pattern is filled up with, whatever its type, and the order of its keys.
PATTERN = {
    "type": None,
    "interval": 1,
    "month": 0,
    "dayOfMonth": 0,
    "daysOfWeek": [],
    "firstDayOfWeek": "sunday",
    "index": "first",
}
RANGE_KEYS = {"type", "startDate", "endDate", "recurrenceTimeZone", "numberOfOccurrences"}


def stored(pattern: dict, start: date) -> dict:
    """A written recurrence as Graph keeps it and a GET returns it: filled up, its zone UTC."""
    span = {"type": "noEnd", "startDate": start.isoformat(), "endDate": "0001-01-01"}
    span |= {"recurrenceTimeZone": "UTC", "numberOfOccurrences": 0}
    return {"pattern": PATTERN | pattern, "range": span}


def first(pattern: dict, start: date, since: tzinfo, zone: tzinfo) -> date:
    """The day a task becomes due on when ``pattern`` is written with a range from ``start``.

    ``since`` is the zone the range starts in, ``zone`` that of the due date.
    """
    day = start
    if pattern["type"] == "daily":
        begins = datetime.combine(start, time.min, since)
        while datetime.combine(day, time.min, zone) < begins:
            day += timedelta(days=pattern.get("interval", 1))
    else:
        while not _names(pattern, day):
            day += timedelta(days=1)
    return day


def _names(pattern: dict, day: date) -> bool:
    """Whether a weekly, monthly or yearly pattern names this day."""
    if pattern["type"] == "weekly":
        return DAYS[day.weekday()] in pattern["daysOfWeek"]
    in_month = pattern["type"] == "absoluteMonthly" or day.month == pattern["month"]
    return in_month and day.day == min(pattern["dayOfMonth"], monthrange(day.year, day.month)[1])


def advance(day: date, pattern: dict) -> date:
    """Move a due date forward by one recurrence period."""
    kind, interval = pattern["type"], pattern.get("interval", 1)
    if kind in PERIOD_DAYS:
        return day + timedelta(days=interval * PERIOD_DAYS[kind])
    if kind not in PERIOD_MONTHS:
        raise NotImplementedError(f"fake_graph cannot advance a {kind} recurrence")
    months = day.month - 1 + interval * PERIOD_MONTHS[kind]
    year, month = day.year + months // 12, months % 12 + 1
    return day.replace(year=year, month=month, day=min(day.day, monthrange(year, month)[1]))
