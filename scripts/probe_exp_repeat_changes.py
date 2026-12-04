"""Parts 2 and 3 of the follow-up run: PATCH on existing tasks, and copying a repeating task."""

from datetime import date, timedelta

from probe_exp_lifecycle import ROLLED
from probe_exp_repeat_rules import (
    DAILY,
    DAYS,
    SHOWN,
    Found,
    lateness,
    part,
    placed,
    span,
    state,
    weekly,
    wording,
)
from probe_http import Session
from probe_report import Reply, compact, yes

DONE = {"$filter": "status eq 'completed'"}
AFTER = (*ROLLED[1:], "recurrence")  # what is shown of a task once it was completed


async def _made(s: Session, about: str, title: str, fields: dict) -> Reply | None:
    """POST the task a step works on; when that gives no task, conclude so and return None."""
    task = await s.create({"title": title} | fields, SHOWN)
    if task.id:
        return task
    told = task.then("no id came back", why=True)
    s.conclude(f"{about}: not run, the task for it was not created: {told}")
    return None


def kept(read: Reply, s: Session) -> str:
    """The task under the original id after it was completed: D+1 is taken as its asked date."""
    if not read.ok:
        return f"the task afterwards: not read ({read.outcome})"
    if read.get("status") == "completed":
        return "the task is completed itself; no next occurrence under its id"
    return f"the task stays open, D+1 taken as asked: {state(s.today + timedelta(days=1), read, s)}"


def _others(done: Reply, original: str | None) -> list[dict]:
    return [task for task in done.items if task.get("id") != original]


def copied(done: Reply, original: str | None, s: Session) -> str:
    """The completed copy that completing a repeating task added to the list."""
    if not done.ok:
        return f"not read ({done.outcome})"
    copies = _others(done, original)
    if len(copies) != 1:
        return f"{len(copies)} completed task(s) with another id in the list"
    d, copy = s.today, copies[0]
    return (
        f"due date: {wording(d, copy.get('dueDateTime'), s)}; completion date, D taken as asked: "
        f"{wording(d, copy.get('completedDateTime'), s)}; "
        f"recurrence present: {yes(copy.get('recurrence'))}"
    )


async def completing(s: Session, daily: dict) -> None:
    about = "completing a daily task due D with PATCH status completed"
    task = await _made(s, about, "patch 7", daily)
    if task is None:
        return
    reply = await s.call("PATCH", s.task(task), json={"status": "completed"}, show=ROLLED)
    if not reply.ok:
        s.conclude(f"{about}: " + reply.then("", why=True))
        return
    read = await s.call("GET", s.task(task), show=AFTER)
    done = await s.call("GET", s.tasks, params=DONE, listing=True)
    if done.ok and not _others(done, task.id):
        s.say("  no completed task with another id so far; looking again after 5 seconds")
        await s.sleep(5)
        done = await s.call("GET", s.tasks, params=DONE, listing=True)
    for copy in _others(done, task.id):
        shown = compact({key: copy.get(key) for key in AFTER})
        s.say(f"  - a completed task with another id: {shown}")
    s.conclude(f"{about}: accepted ({reply.status}); {kept(read, s)}")
    s.conclude(f"the completed copy that this left in the list: {copied(done, task.id, s)}")


async def preferring(s: Session, found: Found) -> None:
    about = f'a repeating task read with Prefer: outlook.timezone="{s.windows_zone}"'
    source = found.source("daily")
    if source is None:
        s.conclude(f"{about}: not run, part 1 left no daily task in shape {found.shape}")
        return
    headers = {"Prefer": f'outlook.timezone="{s.windows_zone}"'}
    reply = await s.call("GET", s.task(source), headers=headers, show=SHOWN)
    due = reply.get("dueDateTime")
    told = f"dueDateTime {compact(due)} (next to D: {lateness(s.today, due, s)}); "
    told += f"recurrence.range {compact(part(reply, 'range'))}"
    s.conclude(f"{about}: " + reply.then(told, why=True))


async def patching(s: Session, found: Found) -> None:
    d = s.today
    tomorrow, later = d + timedelta(days=1), d + timedelta(days=3)
    zone = None if found.b_rejected else s.windows_zone

    def rule(pattern: dict, start: date) -> dict:
        return {"pattern": pattern, "range": span(start, zone)}

    why = ", because part 1 saw the service reject shape b" if found.b_rejected else ""
    s.conclude(
        f"D = {d:%a} {d}; the recurrences of this part are written in shape {found.shape}{why}"
    )
    plain, moved = {"dueDateTime": s.at(d)}, {"dueDateTime": s.at(later)}
    daily = plain | {"recurrence": rule(DAILY, d)}
    day = DAYS[tomorrow.weekday()]
    cases = [
        ("{recurrence} alone onto a plain task due D", plain, {"recurrence": rule(DAILY, d)}, d),
        ("{dueDateTime D, recurrence} onto a plain task due D", plain, daily, d),
        ("{dueDateTime D, recurrence} onto a plain task without a due date", {}, daily, d),
        ("{dueDateTime D+3} alone onto a daily task due D", daily, moved, later),
        (
            "{dueDateTime D+3, recurrence with startDate D+3} onto a daily task due D",
            daily,
            moved | {"recurrence": rule(DAILY, later)},
            later,
        ),
        (
            f"{{recurrence: weekly on {day}, startDate D}} alone onto a daily task due D, "
            f"D+1 (the first {day}) taken as asked",
            daily,
            {"recurrence": rule(weekly(tomorrow), d)},
            tomorrow,
        ),
    ]
    for number, (what, fields, body, asked) in enumerate(cases, 1):
        about = f"PATCH {what}"
        with s.step(f"({number}) {about}: POST the task, PATCH it, GET it"):
            task = await _made(s, about, f"patch {number}", fields)
            if task is None:
                continue
            reply = await s.call("PATCH", s.task(task), json=body, show=SHOWN)
            told = reply.then("", why=True)
            if reply.ok:
                read = await s.call("GET", s.task(task), show=SHOWN)
                told = f"accepted ({reply.status}); afterwards: " + read.then(state(asked, read, s))
            s.conclude(f"{about}: {told}")
    with s.step("(7) complete a daily task due D, GET it, GET the completed tasks of the list"):
        await completing(s, daily)
    with s.step("(8) GET the daily task of part 1 with the header Prefer: outlook.timezone"):
        await preferring(s, found)


def copy_of(title: str, read: Reply, s: Session) -> dict | None:
    """The request that copies a repeating task as a GET returned it; None when it has no rule.

    The due date just read is written again as midnight in the user's zone. The pattern goes
    back exactly as returned, the range too except its startDate (that due date) and its
    recurrenceTimeZone (the Windows name).
    """
    due, found = placed(read.get("dueDateTime"), s), part(read, "range")
    if due is None or not isinstance(found, dict):
        return None
    day = due.date()
    span_ = found | {"startDate": day.isoformat(), "recurrenceTimeZone": s.windows_zone}
    rule = {"pattern": part(read, "pattern"), "range": span_}
    return {"title": title, "dueDateTime": s.at(day), "recurrence": rule}


def compared(original: Reply, copy: Reply, s: Session) -> str:
    """Whether a copy is due on the original's date and repeats by the original's pattern."""
    due = placed(original.get("dueDateTime"), s)
    was, now = part(original, "pattern"), part(copy, "pattern")
    same = "yes" if was == now else f"NO (the original's {compact(was)}, the copy's {compact(now)})"
    told = state(due.date(), copy, s) if due else "the original's due date cannot be read"
    return (
        f"due date, the original's taken as asked: {told}; pattern equal to the original's: {same}"
    )


async def copying(s: Session, found: Found) -> None:
    s.say("A copy is sent with dueDateTime = the due date just read, written again as midnight in")
    s.say("the user's zone, and recurrence = the pattern as returned plus the returned range, in")
    s.say("which only startDate (that due date) and recurrenceTimeZone (the Windows name) change.")
    for name in ("daily", "weekly on 2 days"):
        about = f"copying the {name} task part 1 created in shape {found.shape}"
        with s.step(f"({name}) GET that task of part 1, POST its copy, GET the copy"):
            source = found.source(name)
            if source is None:
                s.conclude(f"{about}: not run, part 1 left no such task")
                continue
            read = await s.call("GET", s.task(source), show=SHOWN)
            body = copy_of(f"copy {name}", read, s)
            if body is None:
                told = read.then("returned no due date or no range the probe can read")
                s.conclude(f"{about}: not sent: the GET {told}")
                continue
            copy = await s.create(body, SHOWN)
            if not copy.id:
                s.conclude(f"{about}: " + copy.then("no id came back", why=True))
                continue
            again = await s.call("GET", s.task(copy), show=SHOWN)
            told = compared(read, again if again.ok else copy, s)
            s.conclude(f"{about}: accepted ({copy.status}); {told}")
