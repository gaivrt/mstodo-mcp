"""Experiments I (recurrence), L (stale ids) and M (attachments surface)."""

from datetime import date

from probe_exp_dates import cleared
from probe_http import Session, Skip, need
from probe_report import LISTS, Reply, compact, yes

RECURRING = ("recurrence", "dueDateTime")
ROLLED = ("id", "status", "dueDateTime", "completedDateTime")
TITLE = "recur 1 daily"


def _daily(start: date | None) -> dict:
    """A daily patternedRecurrence without an end; ``start`` is its range.startDate."""
    span = {"type": "noEnd"} | ({"startDate": start.isoformat()} if start else {})
    return {"pattern": {"type": "daily", "interval": 1}, "range": span}


def _rollover(copies: list[dict], original: str) -> str:
    """Put into words what completing the recurring task left in the list."""
    kept = next((task for task in copies if task.get("id") == original), None)
    others = [task for task in copies if task.get("id") != original]
    if kept is None:
        return f"the original id is gone; {len(others)} task(s) with its title remain"
    if kept.get("status") == "completed":
        if not others:
            return "the task is simply completed; no next occurrence is visible"
        return f"the original id is completed; {len(others)} new task(s) carry on the series"
    due = f"its dueDateTime is now {compact(kept.get('dueDateTime'))}"
    if any(task.get("status") == "completed" for task in others):
        return f"the original id stays open and a completed copy with a new id is added; {due}"
    return f"the original id stays open and no completed copy is visible; {due}"


async def _titled(s: Session, title: str) -> list[dict]:
    return [task for task in (await s.pages(s.tasks)).items if task.get("title") == title]


def _differing(sent: object, got: object, path: str) -> list[str]:
    """Where two JSON values differ: the property paths, each with both of its values."""
    if isinstance(sent, dict) and isinstance(got, dict):
        pairs = [(key, sent.get(key), got.get(key)) for key in dict.fromkeys([*sent, *got])]
        return [text for key, a, b in pairs for text in _differing(a, b, f"{path}.{key}")]
    return [] if sent == got else [f"{path} (sent {compact(sent)}, returned {compact(got)})"]


async def _round_trip(s: Session, one: Reply | None, due: dict) -> str:
    """POST a task with exactly the recurrence a GET of ``one`` returns; say how it came back."""
    read = await s.call("GET", s.task(one), show=RECURRING)
    rule = read.get("recurrence")
    if not isinstance(rule, dict):
        return "not sent: the GET " + read.then(f"returned recurrence {compact(rule)}")
    body = {"title": "recur round trip", "dueDateTime": due, "recurrence": rule}
    copy = await s.create(body, RECURRING)
    if not copy.ok:
        return copy.then("", why=True)
    again = await s.call("GET", s.task(copy), show=RECURRING)
    differing = _differing(rule, (again if again.ok else copy).get("recurrence"), "recurrence")
    same = f"NO, differing: {'; '.join(differing)}" if differing else "yes"
    return f"accepted ({copy.status}); recurrence of the new task equal to the one sent: {same}"


async def recurrence(s: Session) -> None:
    d = s.today
    due = s.at(d)
    one: Reply | None = None
    five: Reply | None = None
    s.say(f"D = {d} ({d:%A}).")

    with s.step("(1) POST with dueDateTime (D, user zone) and a daily recurrence"):
        body = {"title": TITLE, "dueDateTime": due, "recurrence": _daily(d)}
        one = await s.create(body, RECURRING)
        s.conclude("daily recurrence with a due date on create: " + one.then("accepted"))
    with s.step("(2) the same without dueDateTime"):
        reply = await s.create({"title": "recur 2 no due", "recurrence": _daily(d)}, RECURRING)
        told = f"ACCEPTED; dueDateTime returned: {compact(reply.get('dueDateTime'))}"
        s.conclude("recurrence without a due date: " + reply.then(told))
    with s.step("(3) like (1) but without range.startDate"):
        body = {"title": "recur 3 no start", "dueDateTime": due, "recurrence": _daily(None)}
        reply = await s.create(body, RECURRING)
        span = compact((reply.get("recurrence") or {}).get("range"))
        s.conclude("recurrence without range.startDate: " + reply.then(f"accepted; range {span}"))
    with s.step("(4) weekly on monday and wednesday, firstDayOfWeek sunday"):
        pattern = {
            "type": "weekly",
            "interval": 1,
            "daysOfWeek": ["monday", "wednesday"],
            "firstDayOfWeek": "sunday",
        }
        rule = {"pattern": pattern, "range": {"type": "noEnd", "startDate": d.isoformat()}}
        body = {"title": "recur 4 weekly", "dueDateTime": due, "recurrence": rule}
        reply = await s.create(body, RECURRING)
        told = f"accepted; dueDateTime returned: {compact(reply.get('dueDateTime'))}"
        s.conclude(f"weekly recurrence (D is a {d:%A}): " + reply.then(told))
    with s.step("(5) PATCH recurrence onto a task that has a due date but no recurrence"):
        five = await s.create({"title": "recur 5 added later", "dueDateTime": due}, RECURRING)
        body = {"recurrence": _daily(d)}
        reply = await s.call("PATCH", s.task(five), json=body, show=RECURRING)
        s.conclude("adding a recurrence with PATCH: " + reply.then(f"accepted ({reply.status})"))
    with s.step("(6) PATCH recurrence null on it"):
        reply = await s.call("PATCH", s.task(five), json={"recurrence": None}, show=RECURRING)
        read = await s.call("GET", s.task(five), show=RECURRING)
        gone = "gone" if read.ok and read.get("recurrence") is None else "STILL PRESENT"
        told = f"accepted ({reply.status}); recurrence afterwards: {gone}"
        s.conclude("removing a recurrence with PATCH null: " + reply.then(told))
    with s.step("(1) again: GET it while it is open, then POST a task with the recurrence it has"):
        told = await _round_trip(s, one, due)
        s.conclude(f"a recurrence as GET returns it, sent on create: {told}")
    with s.step("(7) complete the recurring task from (1) with PATCH status completed"):
        original = need(one)
        reply = await s.call("PATCH", s.task(one), json={"status": "completed"}, show=ROLLED)
        s.say(f"  the response carries the original id: {yes(reply.get('id') == original)}")
        copies = await _titled(s, TITLE)
        if len(copies) < 2:
            s.say("  one task with that title so far; looking again after 5 seconds")
            await s.sleep(5)
            copies = await _titled(s, TITLE)
        s.say(f"  tasks titled '{TITLE}' in the temp list: {len(copies)}")
        for task in copies:
            same = "the original id" if task.get("id") == original else "a new id"
            shown = compact({key: task.get(key) for key in ROLLED[1:]})
            s.say(f"  - {same}: {shown}; recurrence present: {yes(task.get('recurrence'))}")
        told = _rollover(copies, original)
        s.conclude("completing a recurring task with PATCH: " + reply.then(told))

    clearing = [
        (8, ("dueDateTime",), "the due date of a recurring task"),
        (9, ("dueDateTime", "recurrence"), "due date and recurrence in one request"),
    ]
    for number, names, about in clearing:
        nulled = " and ".join(names)
        with s.step(f"({number}) a new task like (1): PATCH {nulled} null, then GET it"):
            fresh = {"title": f"recur {number}", "dueDateTime": due, "recurrence": _daily(d)}
            task = await s.create(fresh, RECURRING)
            reply = await s.call("PATCH", s.task(task), json=dict.fromkeys(names), show=RECURRING)
            read = await s.call("GET", s.task(task), show=RECURRING)
            told = cleared(reply, read, "dueDateTime", "recurrence")
            s.conclude(f"clearing {about} with PATCH null: {told}")


def _changed(identifier: str) -> str:
    """The id with its last four characters changed, still shaped like an id."""
    tail = "".join(c if c == "=" else "B" if c == "A" else "A" for c in identifier[-4:])
    return identifier[:-4] + tail


async def stale_ids(s: Session) -> None:
    neighbour: Reply | None = None
    with s.step("(1) DELETE a task, then use its id again"):
        path = s.task(await s.create({"title": "stale"}))
        deleted = await s.call("DELETE", path)
        read = await s.call("GET", path, show=("id",))
        patched = await s.call("PATCH", path, json={"title": "stale again"}, show=("id",))
        again = await s.call("DELETE", path)
        s.conclude(
            f"a deleted task: DELETE {deleted.outcome}; afterwards GET {read.outcome}, "
            f"PATCH {patched.outcome}, DELETE {again.outcome}"
        )
    with s.step("(2) GET a task id whose last four characters were changed"):
        neighbour = await s.create({"title": "stale neighbour"})
        wrong = _changed(need(neighbour))
        s.aliases[wrong] = "{task id, last 4 characters changed}"
        reply = await s.call("GET", f"{s.tasks}/{wrong}", show=("id",))
        s.conclude(f"GET with a changed task id: {reply.outcome}")
    with s.step("(3) GET the tasks of the temp list id with its last four characters changed"):
        wrong = _changed(s.temp_id or "")
        s.aliases[wrong] = "{list id, last 4 characters changed}"
        reply = await s.call("GET", f"{LISTS}/{wrong}/tasks", listing=True)
        s.conclude(f"GET the tasks of a changed list id: {reply.outcome}")
    with s.step("(4) read-only: GET a task of the temp list through the default list"):
        if not s.default_list_id:
            raise Skip("experiment A found no list whose wellknownListName is defaultList")
        s.aliases[s.default_list_id] = "{defaultList}"
        path = f"{LISTS}/{s.default_list_id}/tasks/{need(neighbour)}"
        reply = await s.call("GET", path, show=("id",))
        s.conclude(f"GET a task through a list it is not in: {reply.outcome}")


async def attachments(s: Session) -> None:
    with s.step("(1) a task without attachments"):
        task = await s.create({"title": "no attachments"}, ("hasAttachments",))
        listed = await s.call("GET", s.task(task, "attachments"), listing=True)
        read = await s.call("GET", s.task(task), show=("hasAttachments",))
        flag = compact(read.get("hasAttachments"))
        told = f"{listed.status}, {len(listed.items)} items"
        s.conclude(f"GET attachments of a task without any: {listed.then(told)}")
        s.conclude(f"hasAttachments of that task: {read.then(flag)}")
