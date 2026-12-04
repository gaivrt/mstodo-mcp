"""Experiment C: query options on the task collection, and the product's read to its last page."""

import itertools
from collections import Counter
from collections.abc import Callable
from datetime import UTC, timedelta

from probe_exp_paging import order
from probe_http import Listing, Session
from probe_report import Reply, address, compact, yes

Verdict = Callable[[Reply], str]
LINK = {
    "webUrl": "https://example.com/c",
    "applicationName": "mstodo-mcp probe",
    "displayName": "Example",
}


def _matching(reply: Reply, base: list[dict], wanted: Callable[[dict], bool]) -> str:
    """Compare the returned tasks with the ones ``wanted`` picks from the baseline."""
    expected = {task.get("id") for task in base if wanted(task)}
    got = {task.get("id") for task in reply.items}
    if not expected:
        wrong = f"WRONG RESULT ({len(got)} task(s) returned, none expected)"
        return wrong if got else "correct (no task returned, none expected)"
    if got == expected:
        return f"correct ({len(got)} of {len(expected)} expected tasks)"
    if got < expected and reply.get("@odata.nextLink"):
        return f"first page only ({len(got)} of {len(expected)} expected tasks, nextLink present)"
    hits, extra = len(got & expected), len(got - expected)
    return f"WRONG RESULT ({hits} of {len(expected)} expected tasks, {extra} unexpected)"


def _due_filter(reply: Reply) -> str:
    got = {task.get("title") for task in reply.items}
    undated = sum(task.get("dueDateTime") is None for task in reply.items)
    return (
        f"accepted, {len(reply.items)} items; the task due D returned: {yes('page 04' in got)}; "
        f"the task due D+1 returned: {yes('page 05' in got)}; tasks without a due date: {undated}"
    )


def _order_by(name: str, word: str) -> Verdict:
    """The verdict on an $orderby by a date property: its values in the returned order."""

    def verdict(reply: Reply) -> str:
        values = [(task.get(name) or {}).get("dateTime") for task in reply.items]
        runs = [f"{value} x{len(list(group))}" for value, group in itertools.groupby(values)]
        return f"accepted; {word} values in the returned order: {', '.join(runs)}"

    return verdict


def _selected(reply: Reply) -> str:
    names = sorted({key for task in reply.items for key in task})
    exact = set(names) - {"@odata.etag"} == {"id", "title", "status"}
    return f"accepted; properties returned: {compact(names)}; only the selected ones: {yes(exact)}"


def _expanded(kind: str) -> Verdict:
    def verdict(reply: Reply) -> str:
        carrying = sum(kind in task for task in reply.items)
        target = next((task for task in reply.items if task.get("title") == "page 06"), {})
        children = target.get(kind)
        count = len(children) if isinstance(children, list) else "no"
        return (
            f"accepted; {carrying} of {len(reply.items)} tasks carry {kind}; page 06, which "
            f"has one step and one link, shows {count} item(s)"
        )

    return verdict


def open_read(listing: Listing, base: list[dict]) -> str:
    """Compare the open tasks that were read page by page with the baseline's open tasks."""
    sizes = [len(reply.items) for reply in listing.replies if reply.ok]
    got = Counter(task.get("id") for task in listing.items)
    status = {task.get("id"): task.get("status") for task in base}
    wanted = {key for key, value in status.items() if value != "completed"}
    faults = {
        "missing": len(wanted - got.keys()),
        "completed among them": sum(status.get(key) == "completed" for key in got),
        "not in the baseline": sum(key not in status for key in got),
        "returned twice": sum(count > 1 for count in got.values()),
    }
    exact = "yes"
    if any(faults.values()):
        exact = f"NO ({', '.join(f'{name}: {count}' for name, count in faults.items())})"
    told = f"{len(sizes)} page(s) with {', '.join(map(str, sizes))} item(s)"
    told += f"; exactly the {len(wanted)} open tasks of the baseline: {exact}"
    return told + (f"; STOPPED EARLY: {listing.problem}" if listing.problem else "")


async def query_options(s: Session) -> None:
    d = s.today
    found = {str(task.get("title")): task for task in (await s.pages(s.tasks)).items}
    s.say("Preparation: page 01 and 02 completed, page 03 importance high, page 04 due D,")
    s.say("page 05 due D+1, page 06 gets one step and one linked resource.")
    preparation = [
        (1, "", "PATCH", {"status": "completed"}),
        (2, "", "PATCH", {"status": "completed"}),
        (3, "", "PATCH", {"importance": "high"}),
        (4, "", "PATCH", {"dueDateTime": s.at(d)}),
        (5, "", "PATCH", {"dueDateTime": s.at(d + timedelta(days=1))}),
        (6, "checklistItems", "POST", {"displayName": "probe step"}),
        (6, "linkedResources", "POST", LINK),
    ]
    for number, child, method, body in preparation:
        with s.step(f"prepare page {number:02d}"):
            path = s.task(found.get(f"page {number:02d}"), *([child] if child else []))
            await s.call(method, path, json=body)

    base = (await s.pages(s.tasks)).items
    done = sum(task.get("status") == "completed" for task in base)
    s.say(f"Baseline read back: {len(base)} tasks, {done} completed. One GET per option follows.")
    hour_ago = f"{s.current.astimezone(UTC) - timedelta(hours=1):%Y-%m-%dT%H:%M:%SZ}"
    before, after = d - timedelta(days=1), d + timedelta(days=2)
    s.say(f"The filters on the completion date use D-1 = {before} and D+2 = {after}.")
    since = f"completedDateTime/dateTime ge '{before}T00:00:00'"
    later = f"completedDateTime/dateTime ge '{after}T00:00:00'"
    completion_order = _order_by("completedDateTime", "completion")

    def created_order(reply: Reply) -> str:
        stamps = [task.get("createdDateTime") for task in reply.items]
        return f"accepted, {len(stamps)} items; createdDateTime runs {order(stamps)}"

    def counted(reply: Reply) -> str:
        count = reply.get("@odata.count")
        shown = "absent" if count is None else f"= {compact(count)}"
        return f"accepted; @odata.count {shown} (tasks in the list: {len(base)})"

    def matching(wanted: Callable[[dict], bool]) -> Verdict:
        return lambda reply: _matching(reply, base, wanted)

    def titled(task: dict) -> bool:
        return "page 0" in str(task.get("title"))

    def completed(task: dict) -> bool:
        return task.get("status") == "completed"

    options: list[tuple[dict[str, str], Verdict]] = [
        ({"$filter": "status ne 'completed'"}, matching(lambda t: t.get("status") != "completed")),
        ({"$filter": "status eq 'completed'"}, matching(lambda t: t.get("status") == "completed")),
        ({"$filter": "importance eq 'high'"}, matching(lambda t: t.get("importance") == "high")),
        ({"$filter": "contains(title,'page 0')"}, matching(titled)),
        ({"$filter": f"dueDateTime/dateTime ge '{d}T00:00:00'"}, _due_filter),
        ({"$filter": f"lastModifiedDateTime ge {hour_ago}"}, matching(lambda t: True)),
        ({"$orderby": "createdDateTime desc"}, created_order),
        ({"$orderby": "dueDateTime/dateTime"}, _order_by("dueDateTime", "due")),
        ({"$select": "id,title,status"}, _selected),
        ({"$count": "true"}, counted),
        ({"$search": '"page"'}, lambda reply: f"accepted, {len(reply.items)} items"),
        *[({"$expand": kind}, _expanded(kind)) for kind in ("checklistItems", "linkedResources")],
        ({"$expand": "attachments"}, _expanded("attachments")),
        ({"$filter": since}, matching(completed)),
        ({"$filter": later}, matching(lambda t: False)),
        ({"$filter": f"status eq 'completed' and {since}"}, matching(completed)),
        ({"$orderby": "completedDateTime/dateTime desc"}, completion_order),
    ]
    for number, (params, verdict) in enumerate(options, start=1):
        label = "&".join(f"{name}={value}" for name, value in params.items())
        with s.step(f"({number})"):
            reply = await s.call("GET", s.tasks, params=params, listing=True)
            s.conclude(f"{label}: " + (verdict(reply) if reply.ok else reply.then("")))

    with s.step(f"({len(options) + 1}) the open tasks with $top=3, every @odata.nextLink followed"):
        params = {"$filter": "status ne 'completed'", "$top": "3"}
        listing = await s.pages(s.tasks, params=params)
        first = listing.replies[0]
        s.say(f"GET {address(s.tasks, params, s.aliases)}")
        s.say(first.line(listing=True))
        for link in listing.links:
            s.say(f"  nextLink: {address(link, None, s.aliases)}")
        sizes = [len(reply.items) for reply in listing.replies if reply.ok]
        s.say(f"  followed to the end: statuses {listing.statuses}, items per page {sizes}")
        if listing.problem:
            s.say(f"  STOPPED EARLY: {listing.problem}")
        told = first.then(open_read(listing, base))
        s.conclude(f"$filter=status ne 'completed'&$top=3, followed to the end: {told}")
