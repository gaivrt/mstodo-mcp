"""Experiment J: what Graph does with completedDateTime, on its own and when it is written."""

from datetime import UTC, datetime, time, timedelta

from probe_exp_dates import explain, instant
from probe_http import Session
from probe_report import Reply, compact

DONE = ("status", "completedDateTime")


def _apart(s: Session) -> str:
    """When the candidates of ``stamped`` differ: while the local and the UTC date differ."""
    offset = s.current.astimezone(s.zone).utcoffset() or timedelta(0)
    if not offset:
        return "they never differ in this zone"
    edge = f"{datetime.min + offset % timedelta(days=1):%H:%M}"
    span = f"00:00 and {edge}" if offset > timedelta(0) else f"{edge} and 24:00"
    return f"they differ only between {span} local time"


def stamped(returned: object, s: Session) -> str:
    """Say how a completion time that Graph set by itself relates to the current time."""
    if returned is None:
        return "absent"
    got, now = instant(returned, s), s.current
    if got is None:
        return "not interpreted by the probe"
    utc_day, local_day = now.astimezone(UTC).date(), now.astimezone(s.zone).date()
    candidates = [
        (datetime.combine(utc_day, time.min, UTC), "midnight UTC of the current UTC date"),
        (datetime.combine(local_day, time.min, UTC), "midnight UTC of the current local date"),
        (datetime.combine(local_day, time.min, s.zone), "local midnight of the current local date"),
    ]
    names = [text for moment, text in candidates if got == moment]
    if len(names) > 1:
        return f"{' = '.join(names)} (the same instant right now; {_apart(s)})"
    if names:
        return names[0]
    if abs(got - now) <= timedelta(minutes=10):
        return "the current instant"
    return f"something else: {(got - now) / timedelta(hours=1):+.2f} h from now"


def _written(reply: Reply, value: dict, s: Session) -> str:
    """Verdict for a request that wrote ``value`` as completedDateTime."""
    returned = reply.get("completedDateTime")
    state = f"status {compact(reply.get('status'))}, completedDateTime {compact(returned)}"
    return reply.then(f"{reply.status}; {explain(returned, value, s)}; {state}")


async def completion_date(s: Session) -> None:
    now = s.current
    local = now.astimezone(s.zone)
    s.say(f"Current time: {now.astimezone(UTC):%Y-%m-%d %H:%M:%S} UTC")
    s.say(f"            = {local:%Y-%m-%d %H:%M:%S} in {s.zone.key} (UTC{local:%z})")
    yesterday = s.today - timedelta(days=1)
    one: Reply | None = None
    three: Reply | None = None

    with s.step("(1) PATCH status completed on an open task"):
        one = await s.create({"title": "done 1"}, DONE)
        reply = await s.call("PATCH", s.task(one), json={"status": "completed"}, show=DONE)
        returned = reply.get("completedDateTime")
        told = f"completedDateTime is {stamped(returned, s)}; returned {compact(returned)}"
        s.conclude("PATCH status completed: " + reply.then(told))
    with s.step("(2) PATCH status notStarted on it"):
        reply = await s.call("PATCH", s.task(one), json={"status": "notStarted"}, show=DONE)
        gone = "gone" if reply.get("completedDateTime") is None else "STILL PRESENT"
        told = reply.then(f"completedDateTime {gone}")
        s.conclude(f"reopening with PATCH status notStarted: {told}")
    with s.step("(3) POST with status completed and no date"):
        three = await s.create({"title": "done 3", "status": "completed"}, DONE)
        returned = three.get("completedDateTime")
        told = f"completedDateTime is {stamped(returned, s)}; returned {compact(returned)}"
        s.conclude("POST status completed without a date: " + three.then(told))

    creations = [
        ("4", "yesterday T00:00:00 in the user zone", s.at(yesterday)),
        ("5", "yesterday T00:00:00 in UTC", s.at(yesterday, zone="UTC")),
        ("6", "yesterday T15:30:00 in the user zone", s.at(yesterday, "15:30:00")),
    ]
    for number, label, value in creations:
        with s.step(f"({number}) POST with status completed and completedDateTime {label}"):
            body = {"title": f"done {number}", "status": "completed", "completedDateTime": value}
            reply = await s.create(body, DONE)
            s.conclude(f"completedDateTime on create, {label}: {_written(reply, value, s)}")

    with s.step("(7) PATCH completedDateTime (three days ago, T00:00:00 UTC) on a completed task"):
        value = s.at(s.today - timedelta(days=3), zone="UTC")
        reply = await s.call("PATCH", s.task(three), json={"completedDateTime": value}, show=DONE)
        s.conclude(f"completedDateTime on update (PATCH): {_written(reply, value, s)}")
    with s.step("(8) PATCH completedDateTime null on a completed task"):
        reply = await s.call("PATCH", s.task(three), json={"completedDateTime": None}, show=DONE)
        state = f"status {compact(reply.get('status'))}, "
        state += f"completedDateTime {compact(reply.get('completedDateTime'))}"
        s.conclude("PATCH completedDateTime null: " + reply.then(f"{reply.status}; {state}"))
    with s.step("(9) POST with a completedDateTime but status notStarted"):
        value = s.at(yesterday)
        body = {"title": "done 9", "status": "notStarted", "completedDateTime": value}
        reply = await s.create(body, DONE)
        told = _written(reply, value, s)
        s.conclude(f"completedDateTime with status notStarted on create: {told}")
