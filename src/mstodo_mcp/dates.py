"""Date and time conversion for Microsoft Graph To Do tasks.

Graph carries dates as dateTimeTimeZone, e.g. ``{"dateTime": "2026-12-04T16:00:00.0000000",
"timeZone": "UTC"}``: a wall time without an offset plus the name of the zone it is in.
The task fields give that value different meanings:

* ``dueDateTime`` is a calendar date. The service keeps 00:00 of that day in the zone named
  on write and reports that instant back in UTC, so a write must name the user's zone and a
  read must convert to the user's zone before taking the date.
* ``reminderDateTime`` is a real instant.
* ``completedDateTime`` only means a date, and comes in two forms. Completing a task stamps it
  with midnight UTC of the current UTC date, which is the user's date only for a part of the
  day: ``lastModifiedDateTime`` tells the moment for as long as nothing else changed the task.
  The completed copy that Graph keeps of a repeating task, and a task created as completed,
  carry midnight of a day in the zone of the write, reported in UTC like a due date. A write
  to an existing task cannot set it.
"""

import re
from contextlib import suppress
from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from zoneinfo import ZoneInfo, available_timezones

from tzlocal import get_localzone
from tzlocal.windows_tz import tz_win as _IANA_TO_WINDOWS
from tzlocal.windows_tz import win_tz as _WINDOWS_TO_IANA

_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_DAYS_AHEAD = re.compile(r"\+(\d+)d")
_ISO_DATETIME = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}\S*")
_CLOCK = re.compile(r"\d{2}:\d{2}")

_DATE_FORMS = "YYYY-MM-DD, 'today', 'tomorrow' or '+Nd' (N days from today, e.g. '+3d')"
_DATETIME_FORMS = (
    "'YYYY-MM-DD HH:MM', 'YYYY-MM-DDTHH:MM[:SS]' (optionally ending in Z or an offset such "
    "as +08:00), or 'today', 'tomorrow' or '+Nd' followed by HH:MM, e.g. 'tomorrow 09:00'"
)


_ZONE_HINT = (
    "Set MSTODO_TIMEZONE to an IANA time zone name such as 'Asia/Shanghai' or 'America/New_York'."
)
_NO_SYSTEM_ZONE = f"Could not determine the system time zone. {_ZONE_HINT}"


def user_zone(override: str | None = None) -> ZoneInfo:
    """Return the user's time zone: ``override`` (an IANA name) if given, else the system's.

    Raises ``ValueError`` when the override, or the zone the system reports, is not an IANA zone.
    """
    if override:
        if override not in available_timezones():
            raise ValueError(f"Unknown time zone {override!r}. {_ZONE_HINT}")
        return ZoneInfo(override)
    try:
        zone = get_localzone()
    except Exception as error:
        raise ValueError(_NO_SYSTEM_ZONE) from error
    # A system without a zone name makes tzlocal answer with a zone keyed "local", or with one
    # that has no key at all. Graph could not be told which zone that is.
    if getattr(zone, "key", None) not in available_timezones():
        raise ValueError(_NO_SYSTEM_ZONE)
    return zone


def graph_zone_name(zone: ZoneInfo) -> str:
    """Name ``zone`` for a Graph write: its Windows name if it has one, else its IANA key."""
    return _IANA_TO_WINDOWS.get(zone.key, zone.key)


def parse_date(text: str, zone: ZoneInfo, *, today: date | None = None) -> date:
    """Parse ``YYYY-MM-DD``, ``today``, ``tomorrow`` or ``+Nd``.

    Relative forms count from ``today``, which defaults to the current date in ``zone``.
    """
    cleaned = text.strip().lower()
    start = today or datetime.now(zone).date()
    with suppress(ValueError, OverflowError):  # e.g. 2026-02-30: reported like any bad input
        if cleaned == "today":
            return start
        if cleaned == "tomorrow":
            return start + timedelta(days=1)
        if days_ahead := _DAYS_AHEAD.fullmatch(cleaned):
            return start + timedelta(days=int(days_ahead[1]))
        if _ISO_DATE.fullmatch(cleaned):
            return date.fromisoformat(cleaned)
    raise ValueError(f"Invalid date {text!r}. Use {_DATE_FORMS}.")


def parse_local_datetime(text: str, zone: ZoneInfo, *, today: date | None = None) -> datetime:
    """Parse a date and time into an aware datetime in ``zone``.

    Input without an offset is wall time in ``zone``; input ending in ``Z`` or an offset is
    converted to ``zone``.
    """
    cleaned = text.strip().upper()
    day_text, _, clock_text = cleaned.rpartition(" ")
    parsed = None
    with suppress(ValueError):
        if _ISO_DATETIME.fullmatch(cleaned):
            parsed = datetime.fromisoformat(cleaned)
        elif _CLOCK.fullmatch(clock_text):
            day = parse_date(day_text, zone, today=today)
            parsed = datetime.combine(day, time.fromisoformat(clock_text))
    if parsed is None:
        raise ValueError(f"Invalid date and time {text!r}. Use {_DATETIME_FORMS}.")
    return parsed.replace(tzinfo=zone) if parsed.tzinfo is None else parsed.astimezone(zone)


def encode_date(d: date, zone: ZoneInfo) -> dict[str, str]:
    """Encode a due date as midnight of ``d`` in ``zone``."""
    return encode_datetime(datetime.combine(d, time()), zone)


def encode_datetime(dt: datetime, zone: ZoneInfo) -> dict[str, str]:
    """Encode an instant as wall time in ``zone``; a naive ``dt`` is taken to be in ``zone``."""
    local = dt if dt.tzinfo is None else dt.astimezone(zone)
    return {
        "dateTime": local.replace(tzinfo=None).isoformat(timespec="seconds"),
        "timeZone": graph_zone_name(zone),
    }


@cache
def _zone_named(name: str | None) -> ZoneInfo:
    """Resolve the zone name of a Graph value: a Windows name or an IANA name."""
    key = _WINDOWS_TO_IANA.get(name, name)
    if key not in available_timezones():
        raise ValueError(f"Unknown time zone {name!r} in a Microsoft Graph date value.")
    return ZoneInfo(key)


def decode_datetime(value: dict | None, zone: ZoneInfo) -> datetime | None:
    """Read a Graph dateTimeTimeZone in its own zone and convert it to ``zone``."""
    if not value or not value.get("dateTime"):
        return None
    source = _zone_named(value.get("timeZone"))
    return datetime.fromisoformat(value["dateTime"]).replace(tzinfo=source).astimezone(zone)


def decode_date(value: dict | None, zone: ZoneInfo) -> date | None:
    """Read a due date: the calendar date of the stored instant as seen in ``zone``."""
    moment = decode_datetime(value, zone)
    return None if moment is None else moment.date()


def decode_completed(value: dict | None, modified: datetime, zone: ZoneInfo) -> date | None:
    """Read a completion date, whichever of its two forms Graph reports.

    Exactly midnight UTC is the stamp Graph sets itself: the UTC date of the moment the task
    was completed, which for a part of every day is not the user's date. While the task was
    last changed (``modified``) on that UTC date, the day is the date of that change in
    ``zone``; after a change on another date the stamp is read as written. Any other value is
    midnight of a day in some zone: the date of that instant in ``zone``, as for a due date.
    """
    moment = decode_datetime(value, zone)
    if moment is None:
        return None
    stamped = moment.astimezone(UTC)
    if stamped.time() != time():
        return moment.date()
    same_day = modified.astimezone(UTC).date() == stamped.date()
    return modified.astimezone(zone).date() if same_day else stamped.date()
