"""The live probe against a service that accepts what the fake turns down.

The fake rejects most query options and several request shapes, so the code that evaluates
an accepted answer would run for the first time against the real service. Here a transport
in front of the fake answers those requests in two plausible ways: as a service that
supports the query options, and as one that accepts them and ignores them.
"""

import json

import httpx
import pytest
from fake_graph import FakeGraph
from fake_helpers import (
    BASE,
    api_fixture,  # noqa: F401
    fake_fixture,  # noqa: F401
)
from test_live_probe import OWNED, TROUBLE, list_names, run, seed

pytestmark = pytest.mark.anyio

CHILDREN = ("checklistItems", "linkedResources", "attachments")
PAGE_06 = "page 06, which has one step and one link, shows"


def plain(task: dict) -> dict:
    """A stored task as the API returns it: without its child collections."""
    return {key: value for key, value in task.items() if key not in CHILDREN}


def due(task: dict) -> str:
    return (task.get("dueDateTime") or {}).get("dateTime", "")


def done(task: dict) -> str:
    """When a task was completed; an open task has no such date and sorts before any."""
    return (task.get("completedDateTime") or {}).get("dateTime", "")


def collection(tasks: list[dict], params: dict[str, str]) -> dict:
    """The task collection as a service that supports every query option returns it."""
    rows = [
        plain(task) | {"createdDateTime": f"2026-12-03T08:30:{second:02d}.0000000Z"}
        for second, task in enumerate(tasks)
    ]
    match params:
        case {"$filter": "importance eq 'high'"}:
            rows = [row for row in rows if row["importance"] == "high"]
        case {"$filter": text} if text.startswith("contains"):
            rows = [row for row in rows if "page 0" in row["title"]]
        case {"$filter": text} if text.startswith("dueDateTime"):
            rows = [row for row in rows if due(row) >= text.split("'")[1]]
        case {"$filter": text} if "completedDateTime" in text:  # alone or after the status
            rows = [row for row in rows if done(row) >= text.split("'")[-2]]
        case {"$orderby": "createdDateTime desc"}:
            rows.reverse()
        case {"$orderby": "completedDateTime/dateTime desc"}:
            rows.sort(key=done, reverse=True)
        case {"$orderby": _}:
            rows.sort(key=due)
        case {"$select": names}:
            wanted = names.split(",")
            rows = [{"@odata.etag": 'W/"1"'} | {name: row[name] for name in wanted} for row in rows]
        case {"$count": _}:
            return {"@odata.count": len(rows), "value": rows}
        case {"$expand": kind}:
            rows = [row | {kind: task[kind]} for row, task in zip(rows, tasks, strict=True)]
    return {"value": rows}  # $search and the filter on lastModifiedDateTime match every task


class Accepting(httpx.AsyncBaseTransport):
    """The fake, behind a service that takes every request the fake answers with 400 or 501.

    ``supported`` says what that service does with a query option on the task collection:
    apply it, or ignore it and return the collection as if nothing had been asked.
    """

    def __init__(self, fake: FakeGraph, *, supported: bool) -> None:
        self.fake, self.supported = fake, supported

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        answer = await self.fake.transport.handle_async_request(request)
        if answer.status_code not in (400, 501):
            return answer
        body = json.loads(request.content) if request.content else {}
        path = request.url.path.removeprefix("/v1.0/me/todo/lists").strip("/")
        match request.method, path.split("/"):
            case "POST", [list_id, "tasks"]:  # made from what the fake takes: title and steps
                task_id = self.fake.add_task(list_id, body.get("title") or "(no title)")
                for step in body.get("checklistItems", []):
                    self.fake.add_step(list_id, task_id, step["displayName"])
                return httpx.Response(201, json=plain(self.fake.task(task_id)))
            case "PATCH", [_, "tasks", task_id]:  # taken, and nothing changes
                return httpx.Response(200, json=plain(self.fake.task(task_id)))
            case "GET", [_, "tasks", task_id, kind, child_id]:
                children = self.fake.task(task_id)[kind]
                return httpx.Response(200, json=next(c for c in children if c["id"] == child_id))
            case "GET", [list_id, "tasks"] if self.supported:
                tasks = self.fake.tasks_in(list_id)
                return httpx.Response(200, json=collection(tasks, dict(request.url.params)))
            case "GET", _:  # an option that is ignored: the collection without any option
                again = httpx.Request("GET", str(request.url).partition("?")[0])
                again.headers.update(request.headers)
                return await self.fake.transport.handle_async_request(again)
        return answer


def concluded(report: str, about: str) -> str:
    """What the one summary line that starts with ``about`` says after it."""
    found = [line for line in report.splitlines() if line.startswith(f"  => {about}")]
    assert len(found) == 1, (about, found)
    return found[0].removeprefix(f"  => {about}")


# Requests the fake rejects, and what the probe concludes when they are accepted instead.
ACCEPTED = {
    "$top=100 on /me/todo/lists: ": "accepted (3 lists)",
    "time zone Not/AZone on write: ": "ACCEPTED, returned null",
    "GET a single step by id: ": "200",
    "recurrence without range.startDate: ": "accepted; range null",
    "completedDateTime with status notStarted on create: ": (
        '201; absent; status "notStarted", completedDateTime null'
    ),
    "empty title on create: ": 'ACCEPTED (201); title returned "(no title)"',
    "unknown property on create: ": "accepted (201); the property was ignored: yes",
}
DONE_SINCE = "completedDateTime/dateTime ge '2026-12-02T00:00:00': "  # D-1
DONE_LATER = "$filter=completedDateTime/dateTime ge '2026-12-05T00:00:00': "  # D+2
DONE_ORDER = "accepted; completion values in the returned order: 2026-12-03T00:00:00.0000000 x2"
SUPPORTED = {
    "$filter=importance eq 'high': ": "correct (1 of 1 expected tasks)",
    "$filter=contains(title,'page 0'): ": "correct (9 of 9 expected tasks)",
    "$filter=dueDateTime/dateTime ge '2026-12-03T00:00:00': ": (
        "accepted, 1 items; the task due D returned: no; the task due D+1 returned: yes; "
        "tasks without a due date: 0"
    ),
    "$orderby=createdDateTime desc: ": "accepted, 12 items; createdDateTime runs descending",
    "$orderby=dueDateTime/dateTime: ": (
        "accepted; due values in the returned order: None x10, "
        "2026-12-02T16:00:00.0000000 x1, 2026-12-03T16:00:00.0000000 x1"
    ),
    "$select=id,title,status: ": (
        'accepted; properties returned: ["@odata.etag","id","status","title"]; '
        "only the selected ones: yes"
    ),
    "$count=true: ": "accepted; @odata.count = 12 (tasks in the list: 12)",
    '$search="page": ': "accepted, 12 items",
    "$expand=checklistItems: ": (
        f"accepted; 12 of 12 tasks carry checklistItems; {PAGE_06} 1 item(s)"
    ),
    "$expand=linkedResources: ": (
        f"accepted; 12 of 12 tasks carry linkedResources; {PAGE_06} 1 item(s)"
    ),
    "$expand=attachments: ": f"accepted; 12 of 12 tasks carry attachments; {PAGE_06} 0 item(s)",
    f"$filter={DONE_SINCE}": "correct (2 of 2 expected tasks)",
    DONE_LATER: "correct (no task returned, none expected)",
    "$orderby=completedDateTime/dateTime desc: ": f"{DONE_ORDER}, None x10",
}
IGNORED = {  # the first page of ten tasks comes back, whatever was asked
    "$filter=importance eq 'high': ": "WRONG RESULT (1 of 1 expected tasks, 9 unexpected)",
    "$filter=contains(title,'page 0'): ": "WRONG RESULT (9 of 9 expected tasks, 1 unexpected)",
    "$filter=dueDateTime/dateTime ge '2026-12-03T00:00:00': ": (
        "accepted, 10 items; the task due D returned: yes; the task due D+1 returned: yes; "
        "tasks without a due date: 8"
    ),
    "$orderby=createdDateTime desc: ": "accepted, 10 items; createdDateTime runs all equal",
    "$orderby=dueDateTime/dateTime: ": (
        "accepted; due values in the returned order: None x3, "
        "2026-12-02T16:00:00.0000000 x1, 2026-12-03T16:00:00.0000000 x1, None x5"
    ),
    "$select=id,title,status: ": '"status","title"]; only the selected ones: no',
    "$count=true: ": "accepted; @odata.count absent (tasks in the list: 12)",
    '$search="page": ': "accepted, 10 items",
    "$expand=checklistItems: ": (
        f"accepted; 0 of 10 tasks carry checklistItems; {PAGE_06} no item(s)"
    ),
    "$expand=linkedResources: ": (
        f"accepted; 0 of 10 tasks carry linkedResources; {PAGE_06} no item(s)"
    ),
    "$expand=attachments: ": f"accepted; 0 of 10 tasks carry attachments; {PAGE_06} no item(s)",
    f"$filter={DONE_SINCE}": "WRONG RESULT (2 of 2 expected tasks, 8 unexpected)",
    DONE_LATER: "WRONG RESULT (10 task(s) returned, none expected)",
    "$orderby=completedDateTime/dateTime desc: ": f"{DONE_ORDER}, None x8",
}
# The label of this option ends with a time of day, so only the end of the line is compared.
SUPPORTED["$filter=lastModifiedDateTime ge "] = "Z: correct (12 of 12 expected tasks)"
IGNORED["$filter=lastModifiedDateTime ge "] = (
    "Z: first page only (10 of 12 expected tasks, nextLink present)"
)


@pytest.mark.parametrize(("supported", "options"), [(True, SUPPORTED), (False, IGNORED)])
async def test_what_the_fake_rejects_is_evaluated_when_a_service_accepts_it(
    fake, supported, options
):
    seed(fake)
    headers = {"Authorization": f"Bearer {fake.get_token()}"}
    transport = Accepting(fake, supported=supported)
    async with httpx.AsyncClient(transport=transport, base_url=BASE, headers=headers) as api:
        ok, report, _ = await run(api)
    assert ok and "Temporary list deleted: yes" in report
    assert await list_names(fake) == sorted(OWNED)
    assert [text for text in (*TROUBLE, "rejected (") if text in report] == []
    for about, verdict in (ACCEPTED | options).items():
        assert concluded(report, about).endswith(verdict), about


async def test_the_fake_itself_turns_every_one_of_these_requests_down(fake, api):
    seed(fake)
    _, report, _ = await run(api)
    for about in ACCEPTED | SUPPORTED:
        refused = concluded(report, about)
        assert "rejected (400 " in refused or refused == "501 NotImplemented", about
