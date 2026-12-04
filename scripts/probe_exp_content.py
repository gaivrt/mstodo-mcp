"""Experiments F (note body), G (children inline on create), H (steps), K (other fields)."""

from probe_http import Session, need
from probe_report import Reply, compact, yes

BODY = ("body",)
STEP = ("displayName", "isChecked", "createdDateTime", "checkedDateTime")
TEXT = "line 1\nline 2 <b>not bold</b> & more"
HTML = "<p>para <b>bold</b></p><ul><li>item</li></ul>"
LONG = ("0123456789 " * 455)[:5000]
LINK = {
    "webUrl": "https://example.com/x",
    "applicationName": "mstodo-mcp probe",
    "displayName": "Example",
}


def _note(reply: Reply, written: str) -> str:
    """Compare the returned note with the content that was written."""
    body = reply.get("body")
    if not isinstance(body, dict):
        return f"body is {compact(body)}"
    content = body.get("content")
    lengths = f"{len(str(content))} characters returned, {len(written)} written"
    same = "unchanged" if content == written else f"CHANGED ({lengths})"
    return f"contentType returned {compact(body.get('contentType'))}, content {same}"


def _checked(listed: Reply, created: Reply) -> str:
    """What the collection shows of a step that was created with isChecked true."""
    mine = next((step for step in listed.items if step.get("id") == created.id), None)
    if mine is None:
        return listed.then("the new step is not in the collection")
    checked, stamp = compact(mine.get("isChecked")), compact(mine.get("checkedDateTime"))
    return f"isChecked {checked}, checkedDateTime {stamp}"


async def note_body(s: Session) -> None:
    one: Reply | None = None
    with s.step("(1) POST with a text body"):
        body = {"content": TEXT, "contentType": "text"}
        one = await s.create({"title": "body 1 text", "body": body}, BODY)
        s.conclude("text body on create: " + one.then(_note(one, TEXT)))
    with s.step("(2) POST with an html body"):
        body = {"content": HTML, "contentType": "html"}
        reply = await s.create({"title": "body 2 html", "body": body}, BODY)
        s.conclude("html body on create: " + reply.then(_note(reply, HTML)))
    with s.step("(3) PATCH the body of (1) with new text"):
        text = "updated line 1\nupdated line 2"
        body = {"content": text, "contentType": "text"}
        shown = ("body", "bodyLastModifiedDateTime")
        reply = await s.call("PATCH", s.task(one), json={"body": body}, show=shown)
        stamp = compact(reply.get("bodyLastModifiedDateTime"))
        told = f"{_note(reply, text)}; bodyLastModifiedDateTime {stamp}"
        s.conclude("text body on update: " + reply.then(told))
    with s.step("(4) POST without a body"):
        reply = await s.create({"title": "body 4 none"}, BODY)
        told = f"body is {compact(reply.get('body'))}"
        s.conclude("task created without a body: " + reply.then(told))
    with s.step("(5) POST with a text body of 5,000 characters"):
        body = {"content": LONG, "contentType": "text"}
        reply = await s.create({"title": "body 5 long", "body": body})
        s.conclude("5,000-character text body: " + reply.then(_note(reply, LONG)))
    with s.step("(6) PATCH the body of (1) with empty text content, then GET the task"):
        body = {"content": "", "contentType": "text"}
        reply = await s.call("PATCH", s.task(one), json={"body": body}, show=BODY)
        read = await s.call("GET", s.task(one), show=BODY)
        told = f"accepted ({reply.status}); body afterwards: {read.then(compact(read.get('body')))}"
        s.conclude("clearing a note with empty text content: " + reply.then(told))


async def inline_children(s: Session) -> None:
    with s.step("(1) POST a task with checklistItems inline"):
        steps = [{"displayName": "step a"}, {"displayName": "step b"}]
        reply = await s.create({"title": "inline steps", "checklistItems": steps})
        count = "not read"
        if reply.ok:
            listed = await s.call("GET", s.task(reply, "checklistItems"), listing=True)
            count = listed.then(str(len(listed.items)))
        told = f"accepted ({reply.status}); steps the task has afterwards: {count}"
        s.conclude("checklistItems inline on create: " + reply.then(told))
    with s.step("(2) POST a task with linkedResources inline"):
        reply = await s.create({"title": "inline link", "linkedResources": [LINK]})
        count, names = "not read", []
        if reply.ok:
            listed = await s.call("GET", s.task(reply, "linkedResources"), dump=True)
            count = listed.then(str(len(listed.items)))
            names = sorted({key for item in listed.items for key in item})
        told = f"accepted ({reply.status}); links the task has afterwards: {count}"
        told += f"; properties of a link: {compact(names)}"
        s.conclude("linkedResources inline on create: " + reply.then(told))


async def steps(s: Session) -> None:
    task: Reply | None = None
    made: dict[str, Reply] = {}
    names = ("s1", "s2", "s3")

    def item(name: str) -> str:
        return s.task(task, "checklistItems", need(made.get(name)))

    with s.step("(1) POST three checklistItems one after another"):
        task = await s.create({"title": "steps"})
        for name in names:
            path = s.task(task, "checklistItems")
            made[name] = await s.call("POST", path, json={"displayName": name}, show=STEP[:3])
        s.conclude(f"creating steps: statuses {[reply.status for reply in made.values()]}")
    with s.step("(2) GET the collection"):
        listed = await s.call("GET", s.task(task, "checklistItems"), dump=True)
        got = [item.get("displayName") for item in listed.items]
        stamps = [item.get("createdDateTime") for item in listed.items]
        if got == list(names):
            way = "creation order"
        else:
            way = "REVERSE creation order" if got == list(names)[::-1] else "another order"
        distinct = yes(len(set(stamps)) == len(stamps))
        told = f"returned as {compact(got)} ({way}); createdDateTime values distinct: {distinct}"
        s.conclude("order of steps: " + listed.then(told))
    with s.step("(3) PATCH isChecked true on s2"):
        reply = await s.call("PATCH", item("s2"), json={"isChecked": True}, show=STEP)
        stamp = compact(reply.get("checkedDateTime"))
        s.conclude("checking a step: " + reply.then(f"{reply.status}; checkedDateTime {stamp}"))
    with s.step("(4) PATCH displayName on s3"):
        reply = await s.call("PATCH", item("s3"), json={"displayName": "s3 renamed"}, show=STEP)
        s.conclude("renaming a step: " + reply.then(str(reply.status)))
    with s.step("(5) GET one step by its id"):
        reply = await s.call("GET", item("s2"), dump=True)
        s.conclude(f"GET a single step by id: {reply.outcome}")
    with s.step("(6) DELETE s1"):
        reply = await s.call("DELETE", item("s1"))
        s.conclude(f"DELETE a step: {reply.outcome}")
    with s.step("(7) GET the collection again"):
        listed = await s.call("GET", s.task(task, "checklistItems"), dump=True)
        got = [item.get("displayName") for item in listed.items]
        s.conclude("steps after the changes: " + listed.then(compact(got)))
    with s.step("(8) POST a checklistItem with isChecked true, then GET the collection"):
        path, body = s.task(task, "checklistItems"), {"displayName": "s4", "isChecked": True}
        reply = await s.call("POST", path, json=body, show=STEP)
        listed = await s.call("GET", path, dump=True)
        told = f"accepted ({reply.status}); afterwards: {_checked(listed, reply)}"
        s.conclude("creating a step that is already checked: " + reply.then(told))


async def other_fields(s: Session) -> None:
    task: Reply | None = None
    with s.step("(1) PATCH status to inProgress, waitingOnOthers, deferred in turn"):
        task = await s.create({"title": "fields"})
        seen = []
        for status in ("inProgress", "waitingOnOthers", "deferred"):
            reply = await s.call("PATCH", s.task(task), json={"status": status}, show=("status",))
            seen.append(f"{status} " + reply.then(f"{reply.status}"))
        s.conclude("other status values: " + ", ".join(seen))
    with s.step("(2) PATCH importance low, then high"):
        seen = []
        for importance in ("low", "high"):
            body = {"importance": importance}
            reply = await s.call("PATCH", s.task(task), json=body, show=("importance",))
            seen.append(f"{importance} " + reply.then(f"{reply.status}"))
        s.conclude("importance values: " + ", ".join(seen))
    with s.step("(3) PATCH categories"):
        body = {"categories": ["Probe category"]}
        reply = await s.call("PATCH", s.task(task), json=body, show=("categories",))
        told = f"{reply.status}; returned {compact(reply.get('categories'))}"
        s.conclude("categories: " + reply.then(told))
    with s.step("(4) PATCH a title of 300 characters that ends with an emoji"):
        title = ("long title " * 28)[:299] + "🚀"
        reply = await s.call("PATCH", s.task(task), json={"title": title})
        returned = reply.get("title")
        size = len(returned) if isinstance(returned, str) else "no"
        told = f"{reply.status}; kept unchanged: {yes(returned == title)} ({size} characters back)"
        s.conclude("300-character title with an emoji: " + reply.then(told))
    with s.step('(5) POST with the title ""'):
        reply = await s.create({"title": ""}, ("title",))
        told = f"ACCEPTED ({reply.status}); title returned {compact(reply.get('title'))}"
        s.conclude("empty title on create: " + reply.then(told))
    with s.step("(6) POST with an unknown property"):
        reply = await s.create({"title": "x", "nonsense": 1}, ("title", "nonsense"))
        ignored = yes(reply.get("nonsense") is None)
        told = f"accepted ({reply.status}); the property was ignored: {ignored}"
        s.conclude("unknown property on create: " + reply.then(told))
    with s.step("(7) POST with only a title: the complete returned JSON"):
        reply = await s.create({"title": "defaults"}, dump=True)
        names = sorted(reply.data) if isinstance(reply.data, dict) else []
        s.conclude("a new task's properties: " + reply.then(compact(names)))
    with s.step("(8) PATCH categories [] on the task that got a category in (3), then GET it"):
        shown = ("categories",)
        reply = await s.call("PATCH", s.task(task), json={"categories": []}, show=shown)
        read = await s.call("GET", s.task(task), show=shown)
        left = read.then(compact(read.get("categories")))
        told = f"accepted ({reply.status}); categories afterwards: {left}"
        s.conclude("clearing categories with an empty array: " + reply.then(told))
