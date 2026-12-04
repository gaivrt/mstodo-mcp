"""Experiments D (due dates) and E (reminders), and how written and returned times compare."""

import re
from datetime import UTC, datetime, time, timedelta, tzinfo
from zoneinfo import ZoneInfo

from probe_http import Session
from probe_report import Reply, compact, yes

DUE = ("dueDateTime",)
REMINDER = ("isReminderOn", "reminderDateTime")
# The Windows zone names the probe writes besides the user's own zone.
ZONES = {"Eastern Standard Time": "America/New_York", "Tokyo Standard Time": "Asia/Tokyo"}
_STAMP = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?")


def _zone(name: object, s: Session) -> tzinfo | None:
    """The zone a dateTimeTimeZone names, when the probe knows it."""
    if name in (s.zone.key, s.windows_zone):
        return s.zone
    try:
        return ZoneInfo(ZONES.get(name, name)) if isinstance(name, str) else None
    except (KeyError, ValueError, OSError):
        return None


def instant(value: object, s: Session) -> datetime | None:
    """A dateTimeTimeZone as an aware moment; None when it cannot be read."""
    if not isinstance(value, dict):
        return None
    match, zone = _STAMP.fullmatch(str(value.get("dateTime"))), _zone(value.get("timeZone"), s)
    if not match or zone is None:
        return None
    micro = int((match[2] or "0")[:6].ljust(6, "0"))
    return datetime.fromisoformat(match[1]).replace(microsecond=micro, tzinfo=zone)


def explain(returned: object, written: dict, s: Session) -> str:
    """Say how a returned dateTimeTimeZone relates to the one the probe wrote."""
    if returned is None:
        return "absent"
    got, wrote = instant(returned, s), instant(written, s)
    if got is None or wrote is None:
        return "not interpreted by the probe"
    day = wrote.date()
    candidates = [
        (wrote, "kept: the written instant"),
        (datetime.combine(day, time.min, wrote.tzinfo), "cut to midnight in the written zone"),
        (datetime.combine(day, time.min, UTC), "moved to midnight UTC of the written date"),
        (datetime.combine(day, time.min, s.zone), "moved to midnight of that date, user zone"),
    ]
    for moment, text in candidates:
        if got == moment:
            return text
    return f"something else: {(got - wrote) / timedelta(hours=1):+.2f} h from the written instant"


def cleared(patch: Reply, read: Reply, *names: str) -> str:
    """What a PATCH that sets properties to null did, and which of them the task still has."""
    told = patch.then(f"accepted ({patch.status})", why=True)
    if not read.ok:
        return f"{told}; afterwards: not read ({read.outcome})"
    left = [f"{name} {'gone' if read.get(name) is None else 'present'}" for name in names]
    return f"{told}; afterwards: {', '.join(left)}"


async def due_dates(s: Session) -> None:
    d, windows, iana = s.today, s.windows_zone, s.zone.key
    s.say(f"D = {d} ({d:%A}). User zone: {windows} (Windows name), {iana} (IANA name).")
    variants = [
        ("1", "T00:00:00 in the user zone", s.at(d)),
        ("2", "T00:00:00 with the IANA name as timeZone", s.at(d, zone=iana)),
        ("3", "T00:00:00 in UTC", s.at(d, zone="UTC")),
        ("4", "T00:00:00 in Eastern Standard Time", s.at(d, zone="Eastern Standard Time")),
        ("5", "T00:00:00 in Tokyo Standard Time", s.at(d, zone="Tokyo Standard Time")),
        ("6", "T15:30:00 in the user zone", s.at(d, "15:30:00")),
        ("7", "T00:00:00.0000000 in the user zone", s.at(d, "00:00:00.0000000")),
        ("8", "time zone Not/AZone", s.at(d, zone="Not/AZone")),
    ]
    verdicts: dict[str, str] = {}
    stored: dict[str, object] = {}
    first: Reply | None = None
    for number, label, value in variants:
        with s.step(f"({number}) dueDateTime {label}"):
            verdicts[number] = "not determined"
            created = await s.create({"title": f"due {number}", "dueDateTime": value}, DUE)
            verdicts[number] = created.then("accepted")
            if not created.ok:
                continue
            first = created if number == "1" else first
            read = await s.call("GET", s.task(created), show=DUE)
            stored[number] = (read if read.ok else created).get("dueDateTime")
            verdicts[number] = explain(stored[number], value, s)
            if number == "8":
                verdicts[number] = f"ACCEPTED, returned {compact(stored[number])}"
            s.say(f"  = {verdicts[number]}")

    with s.step("(1) again: GET with a Prefer: outlook.timezone header"):
        path = s.task(first)
        for name in dict.fromkeys((windows, iana)):
            header = {"Prefer": f'outlook.timezone="{name}"'}
            reply = await s.call(
                "GET", path, headers=header, show=DUE, reply_headers=("Preference-Applied",)
            )
            value = reply.get("dueDateTime")
            applied = reply.headers.get("Preference-Applied", "absent")
            s.conclude(
                f'Prefer: outlook.timezone="{name}" changes the returned dueDateTime: '
                + reply.then(
                    f"{yes(value != stored.get('1'))}; returned {compact(value)}; "
                    f"Preference-Applied: {applied}"
                )
            )

    with s.step("(9) startDateTime T00:00:00 in the user zone"):
        value, start = s.at(d), None
        created = await s.create({"title": "start 1", "startDateTime": value}, ("startDateTime",))
        if created.ok:
            read = await s.call("GET", s.task(created), show=("startDateTime",))
            start = (read if read.ok else created).get("startDateTime")
        told = created.then(f"{explain(start, value, s)}; returned {compact(start)}")
        s.conclude(f"startDateTime, midnight in the user zone: {told}")

    def kept(number: str) -> str:
        verdict = verdicts.get(number, "not run")
        return "yes" if verdict.startswith("kept") else verdict

    midnight = ", ".join(f"({number}) {kept(number)}" for number in "1345")
    s.conclude(f"stored value is the UTC instant of midnight in the written zone: {midnight}")
    s.conclude(f"returned form of variant (1): {compact(stored.get('1'))}")
    s.conclude(f"a non-midnight time (15:30, user zone) is {verdicts.get('6', 'not run')}")
    if "2" in stored and stored["2"] == stored.get("1"):
        verdicts["2"] = "accepted, same stored value as with the Windows name"
    s.conclude(f"IANA zone name on write: {verdicts.get('2', 'not run')}")
    s.conclude(f"seven fractional digits on write: {verdicts.get('7', 'not run')}")
    s.conclude(f"time zone Not/AZone on write: {verdicts.get('8', 'not run')}")

    with s.step("(10) PATCH dueDateTime null on the task of (1), then GET it"):
        reply = await s.call("PATCH", s.task(first), json={"dueDateTime": None}, show=DUE)
        read = await s.call("GET", s.task(first), show=DUE)
        s.conclude("clearing a due date with PATCH null: " + cleared(reply, read, "dueDateTime"))


async def reminders(s: Session) -> None:
    when = s.at(s.today, "23:00:00")
    one: Reply | None = None
    two: Reply | None = None

    def state(reply: Reply) -> str:
        on, at = compact(reply.get("isReminderOn")), compact(reply.get("reminderDateTime"))
        return f"isReminderOn {on}, reminderDateTime {at}"

    with s.step("(1) POST with reminderDateTime (D T23:00:00, user zone), without isReminderOn"):
        one = await s.create({"title": "reminder 1", "reminderDateTime": when}, REMINDER)
        told = explain(one.get("reminderDateTime"), when, s)
        s.conclude(
            "reminderDateTime without isReminderOn on create: "
            + one.then(f"isReminderOn {compact(one.get('isReminderOn'))}; the time is {told}")
        )
    with s.step("(2) POST with reminderDateTime and isReminderOn true"):
        body = {"title": "reminder 2", "reminderDateTime": when, "isReminderOn": True}
        two = await s.create(body, REMINDER)
        s.conclude("reminderDateTime with isReminderOn true on create: " + two.then(state(two)))
    with s.step("(3) PATCH reminderDateTime null on (2)"):
        reply = await s.call("PATCH", s.task(two), json={"reminderDateTime": None}, show=REMINDER)
        s.conclude("PATCH reminderDateTime null: " + reply.then(state(reply)))
    with s.step("(4) PATCH isReminderOn false on (1)"):
        reply = await s.call("PATCH", s.task(one), json={"isReminderOn": False}, show=REMINDER)
        s.conclude("PATCH isReminderOn false: " + reply.then(state(reply)))
