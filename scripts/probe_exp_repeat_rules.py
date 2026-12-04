"""What the follow-up on repeating tasks writes (rules, request shapes) and how it words dates."""

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo

from probe_exp_dates import instant
from probe_http import Session
from probe_report import Reply, compact

SHOWN = ("dueDateTime", "recurrence")
DAILY = {"type": "daily", "interval": 1}
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
WEST = ("Pacific Standard Time", "America/Los_Angeles")  # part 6: its Windows and its IANA name
# The request shapes of part 1. D is the asked due date, written as T00:00:00 in the user's zone.
SHAPES = {
    "a": "dueDateTime D, range.startDate D",
    "b": "like a, plus range.recurrenceTimeZone (the Windows name)",
    "c": "like a, but startDate D-1",
    "d": "like b, with the IANA name in dueDateTime.timeZone and in recurrenceTimeZone",
    "e": "like b, without dueDateTime",
    "f": "like a, but dueDateTime D T00:00:00 in UTC",
}


@dataclass
class Found:
    """What the parts of the follow-up hand on to the parts after them."""

    made: dict[tuple[str, str], Reply] = field(default_factory=dict)  # part 1: by rule and shape
    b_rejected: bool = False  # part 1 saw the service reject shape b
    steps: Reply | None = None  # part 4: the task that was created with its steps inline

    @property
    def shape(self) -> str:
        """The shape parts 2 and 3 work with: b, or a when part 1 saw b rejected."""
        return "a" if self.b_rejected else "b"

    def source(self, rule: str) -> Reply | None:
        """The task part 1 created for a rule in that shape; None when there is none."""
        made = self.made.get((rule, self.shape))
        return made if made and made.id else None


def weekly(*days: date) -> dict:
    """A weekly pattern on the weekdays of ``days``."""
    names = [DAYS[day.weekday()] for day in days]
    return {"type": "weekly", "interval": 1, "daysOfWeek": names, "firstDayOfWeek": "sunday"}


def rules(d: date) -> dict[str, dict]:
    """The patterns the product writes, by name; D is an occurrence of every one of them."""
    monthly = {"type": "absoluteMonthly", "interval": 1, "dayOfMonth": d.day}
    return {
        "daily": DAILY,
        "every 2 days": {"type": "daily", "interval": 2},
        "weekly on 1 day": weekly(d),
        "weekly on 2 days": weekly(d, d + timedelta(days=2)),
        "monthly": monthly,
        "yearly": monthly | {"type": "absoluteYearly", "month": d.month},
    }


def about(name: str, pattern: dict) -> str:
    """A rule's name, followed by the days its pattern names, if it names any."""
    keys = [key for key in ("daysOfWeek", "dayOfMonth", "month") if key in pattern]
    days = ", ".join(f"{key} {compact(pattern[key])}" for key in keys)
    return f"{name} ({days})" if days else name


def span(start: date, zone: str | None = None) -> dict:
    """A range without an end; ``zone`` becomes its recurrenceTimeZone."""
    zoned = {"recurrenceTimeZone": zone} if zone else {}
    return {"type": "noEnd", "startDate": start.isoformat()} | zoned


def shapes(s: Session) -> dict[str, tuple[dict | None, dict]]:
    """Every request shape of part 1: the dueDateTime it sends (or None) and its range."""
    d, windows, iana = s.today, s.windows_zone, s.zone.key
    return {
        "a": (s.at(d), span(d)),
        "b": (s.at(d), span(d, windows)),
        "c": (s.at(d), span(d - timedelta(days=1))),
        "d": (s.at(d, zone=iana), span(d, iana)),
        "e": (None, span(d, windows)),
        "f": (s.at(d, zone="UTC"), span(d)),
    }


def placed(due: object, s: Session, zone: tzinfo | None = None) -> datetime | None:
    """A returned dateTimeTimeZone as a time in ``zone`` (the user's unless given), if readable."""
    if isinstance(due, dict) and due.get("timeZone") == WEST[0]:
        due = due | {"timeZone": WEST[1]}
    moment = instant(due, s)
    return moment.astimezone(zone or s.zone) if moment else None


def lateness(asked: date, due: object, s: Session, zone: tzinfo | None = None) -> str:
    """The short verdict: how many days the calendar date of ``due`` is from the asked one."""
    got = placed(due, s, zone)
    if got is None:
        return "no due date" if due is None else "a due date the probe cannot read"
    days = (got.date() - asked).days
    told = f"{abs(days)} day(s) {'late' if days > 0 else 'early'}" if days else "as asked"
    return told if got.time() == time.min else f"{told}, at {got:%H:%M} instead of midnight"


def wording(asked: date, due: object, s: Session, zone: tzinfo | None = None) -> str:
    """The verdict with both dates: 'asked Fri 2026-12-04, got Sat 2026-12-05: 1 day(s) late'."""
    got = placed(due, s, zone)
    shown = f"{got:%a %Y-%m-%d}" if got else compact(due)
    return f"asked {asked:%a %Y-%m-%d}, got {shown}: {lateness(asked, due, s, zone)}"


def relative(text: object, d: date) -> str:
    """A date as Graph writes it, with its distance from D: '2026-12-05 (D+1)'."""
    try:
        days = (date.fromisoformat(text) - d).days
    except (TypeError, ValueError):
        return compact(text)
    return f"{text} ({f'D{days:+d}' if days else 'D'})"


def part(task: Reply | dict, name: str) -> object:
    """The pattern or the range of a returned task's recurrence; None when it has none."""
    rule = task.get("recurrence")
    return rule.get(name) if isinstance(rule, dict) else None


def stored(task: Reply | dict, d: date) -> str:
    """The range a task came back with: its startDate next to D and its recurrenceTimeZone."""
    found = part(task, "range")
    if not isinstance(found, dict):
        rule = task.get("recurrence")
        return "no recurrence" if rule is None else f"recurrence {compact(rule)}"
    zone = compact(found["recurrenceTimeZone"]) if "recurrenceTimeZone" in found else "absent"
    return f"startDate {relative(found.get('startDate'), d)}, recurrenceTimeZone {zone}"


def state(asked: date, task: Reply | dict, s: Session, zone: tzinfo | None = None) -> str:
    """What a returned task holds: its due date next to the asked one, and its range."""
    return f"{wording(asked, task.get('dueDateTime'), s, zone)}; {stored(task, s.today)}"
