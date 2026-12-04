"""Parts 4 and 5 of the follow-up run: steps given in the creating request, $expand on one task."""

from probe_exp_content import LINK
from probe_exp_repeat_rules import Found
from probe_http import Session
from probe_report import Reply, compact, yes

NAMES = ("s1", "s2", "s3", "s4", "s5")
CHECKED = "s3"  # the one step that is sent with isChecked true
CHILDREN = ("checklistItems", "linkedResources", "attachments")
EXPANDS = ("checklistItems", "checklistItems,linkedResources", "attachments")
INLINE = "five checklistItems (the third with isChecked true) and one linkedResources entry inline"


def order(got: list, sent: tuple[str, ...]) -> str:
    """The names of the returned steps, and how their order relates to the one they were sent in."""
    if got == list(sent):
        way = "the order sent"
    else:
        way = "the REVERSE of the order sent" if got == list(sent)[::-1] else "another order"
    return f"{compact(got)} ({way})"


def steps_told(items: list[dict]) -> list[str]:
    """What the collection shows of the steps that were given inline: one conclusion each."""
    if not items:
        return ["the steps given inline: none came back, the collection is empty"]
    names = [item.get("displayName") for item in items]
    stamps = {str(item.get("createdDateTime")) for item in items}
    marked = [item for item in items if item.get("displayName") == CHECKED]
    checked = [name for name, item in zip(names, items, strict=True) if item.get("isChecked")]
    told = "not among the returned steps"
    if marked:
        flag, stamp = (compact(marked[0].get(key)) for key in ("isChecked", "checkedDateTime"))
        told = f"isChecked {flag}, checkedDateTime {stamp}"
    return [
        f"order of the steps given inline: returned as {order(names, NAMES)}",
        f"createdDateTime values of the steps given inline distinct: "
        f"{yes(len(stamps) == len(items))} ({len(stamps)} value(s) for {len(items)} step(s))",
        f"the step sent with isChecked true ({CHECKED}): {told}; "
        f"steps returned as checked: {compact(checked)}",
    ]


async def inline_steps(s: Session, found: Found) -> None:
    with s.step(f"(1) POST a task with {INLINE}, then GET its checklistItems"):
        steps = [{"displayName": name} for name in NAMES]
        steps[NAMES.index(CHECKED)]["isChecked"] = True
        body = {"title": "inline five", "checklistItems": steps, "linkedResources": [LINK]}
        created = await s.create(body, CHILDREN[:2])
        s.conclude(f"{INLINE} on create: " + created.then(f"accepted ({created.status})", why=True))
        if not created.ok:
            s.say("  rejected with the link: the same five checklistItems once more without it")
            body = {"title": "inline five, no link", "checklistItems": steps}
            created = await s.create(body, CHILDREN[:1])
            told = created.then(f"accepted ({created.status})", why=True)
            s.conclude(f"the same five checklistItems inline, without the link, on create: {told}")
        if not created.id:
            return
        found.steps = created
        listed = await s.call("GET", s.task(created, "checklistItems"), dump=True)
        if not listed.ok:
            s.conclude(f"the steps given inline: not read ({listed.outcome})")
            return
        for line in steps_told(listed.items):
            s.conclude(line)


def expanded(task: Reply, sent: tuple[str, ...]) -> str:
    """Which child collections a task read with $expand carries, and the order of its steps."""
    told = []
    for kind in CHILDREN:
        items = task.get(kind)
        if not isinstance(items, list):
            told.append(f"{kind} {'absent' if items is None else compact(items)}")
        elif kind == "checklistItems" and items:
            names = [item.get("displayName") for item in items if isinstance(item, dict)]
            told.append(f"{kind} {len(items)} item(s), returned as {order(names, sent)}")
        else:
            told.append(f"{kind} {len(items)} item(s)")
    return "; ".join(told)


async def _stand_in(s: Session) -> Reply | None:
    """Part 4 left no task: make one with two steps and one link, one request for each."""
    task = await s.create({"title": "expand stand-in"})
    if not task.id:
        s.conclude("$expand on a single task: not run, " + task.then("no task to read", why=True))
        return None
    for name in NAMES[:2]:
        await s.call("POST", s.task(task, "checklistItems"), json={"displayName": name})
    await s.call("POST", s.task(task, "linkedResources"), json=LINK)
    s.conclude("the task read in this part: made here with 2 steps and 1 link (part 4 left none)")
    return task


async def expanding(s: Session, found: Found) -> None:
    task, sent = found.steps, NAMES
    if task is None:
        with s.step("(0) part 4 left no task: POST one, two steps and one link, one request each"):
            task, sent = await _stand_in(s), NAMES[:2]
        if task is None:
            return
    else:
        s.say("The task: the one part 4 created with its five steps given inline.")
    for number, kinds in enumerate(EXPANDS, 1):
        with s.step(f"({number}) GET the task with $expand={kinds}"):
            reply = await s.call("GET", s.task(task), params={"$expand": kinds}, show=CHILDREN)
            told = f"accepted ({reply.status}); {expanded(reply, sent)}"
            s.conclude(f"$expand={kinds} on a single task: " + reply.then(told, why=True))
