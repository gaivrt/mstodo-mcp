"""Shared by the server tests of due dates and repetitions: what is sent, what a task shows."""

from types import SimpleNamespace

from fake_graph import FakeGraph
from mcp.server.mcpserver import MCPServer
from server_harness import at, graph_request, ok, repeating

DELTA = "/me/todo/lists/delta"
CLEAR = {"dueDateTime": None}  # takes the due date away and, from a task that repeats, the rule
SAME = "nothing was sent: the due date and the repetition are as asked already"
MOVED = "due moved to {}, the first day of the rule"
LISTS = {"dentist": "default", "passport": "default", "flights": "default"} | {
    "veg": "groceries",
    "milk": "groceries",
    "expense": "work",
}


def weekly(day: str, *days: str, **more) -> dict:
    """The fields of a task due on ``day`` that repeats weekly on ``days``, as they are written."""
    return repeating(day, "weekly", daysOfWeek=list(days), firstDayOfWeek="sunday", **more)


def shown(day: str | None) -> dict | None:
    """A due date as a GET shows it: the instant of that Shanghai midnight, in UTC."""
    if not day:
        return None
    return {"dateTime": f"{at(f'{day} 00:00'):%Y-%m-%dT%H:%M:%S}.0000000", "timeZone": "UTC"}


def path_of(ids: SimpleNamespace, name: str) -> str:
    """The path of the seeded task called ``name`` in server_harness.seed."""
    return f"/me/todo/lists/{getattr(ids, LISTS[name])}/tasks/{getattr(ids, name)}"


def sent(fake: FakeGraph) -> list[tuple[str, str, dict | None]]:
    return [(request.method, request.path, request.json) for request in fake.requests]


async def state(fake: FakeGraph, path: str) -> tuple[dict | None, dict | None]:
    """The due date and the recurrence of the task at ``path`` as a GET shows them now."""
    raw = await graph_request(fake, "GET", path)
    return raw.get("dueDateTime"), raw.get("recurrence")


async def outcome(
    fake: FakeGraph, server: MCPServer, handle: str, path: str, change: dict
) -> tuple[str, list[dict], tuple[dict | None, dict | None]]:
    """What ``change`` does to the task at ``path`` when it works.

    The line of the answer after the handle, the bodies of the PATCHes that went out after the
    lists and the task were read, and the task's due date and recurrence afterwards.
    """
    fake.requests.clear()
    text = await ok(server, "update_tasks", updates=[{"task": handle, **change}])
    summary, blank, line = text.split("\n")
    assert (summary, blank, line[: len(handle) + 2]) == ("Updated 1 task.", "", f"{handle}  ")
    requests = sent(fake)
    assert requests[:2] == [("GET", DELTA, None), ("GET", path, None)]
    assert [request[:2] for request in requests[2:]] == [("PATCH", path)] * (len(requests) - 2)
    patches = [body for _, _, body in requests[2:]]
    return line[len(handle) + 2 :], patches, await state(fake, path)


async def changed(
    fake: FakeGraph,
    ids: SimpleNamespace,
    server: MCPServer,
    handles: dict[str, str],
    name: str,
    change: dict,
) -> tuple[str, list[dict], tuple[dict | None, dict | None]]:
    """outcome() for the seeded task called ``name``, under the handle that find_tasks showed."""
    title = fake.task(getattr(ids, name))["title"]
    return await outcome(fake, server, handles[title], path_of(ids, name), change)
