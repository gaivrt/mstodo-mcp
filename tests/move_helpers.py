"""Shared by the tests of move_tasks: requests that fail on the way, and what a move has to keep."""

import itertools
import json
import re
from collections.abc import Callable
from types import SimpleNamespace

import httpx
from fake_graph import FakeGraph
from mcp.server.mcpserver import MCPServer
from server_harness import SHANGHAI, handle_of, ok, task_lines

from mstodo_mcp.dates import decode_date
from mstodo_mcp.model import Task, TaskList

DELTA = "/me/todo/lists/delta"
DOWN = "All connection attempts failed"
UNREACHABLE = f"No valid answer from Microsoft Graph (ConnectError: {DOWN})."
LOST = "No valid answer from Microsoft Graph (ReadError: Connection lost)."
ERROR_500 = "Graph API error 500 (InternalServerError): Injected failure."
TIMED_OUT = (  # what graph.py makes of a 504: {0} is the method of the request
    "No valid answer from Microsoft Graph (ReadTimeout: Graph answered {0} with 504 Gateway "
    "Timeout: the request may or may not have been carried out)."
)
LINK_KEYS = ("webUrl", "displayName", "applicationName", "externalId")
Hit = Callable[[httpx.Request], bool]


def on(method: str, ending: str, nth: int = 1) -> Hit:
    """Picks the ``nth`` request (from 1) of ``method`` whose path ends as the pattern says."""
    count = itertools.count(1)

    def hit(request: httpx.Request) -> bool:
        matches = request.method == method and re.search(f"{ending}$", request.url.path)
        return bool(matches) and next(count) == nth

    return hit


def either(*hits: Hit) -> Hit:
    """Picks every request that one of ``hits`` picks."""
    return lambda request: any([hit(request) for hit in hits])


def disturbed(fake: FakeGraph, hit: Hit, how: str | int = "never") -> httpx.MockTransport:
    """The fake's transport on which the request that ``hit`` picks fails, in the way ``how``.

    "never": it does not arrive. "lost": it arrives and is carried out, and only its answer is
    lost. "down": it does not arrive, and neither does any request after it. A number: Graph
    answers it with that status. The second try of a GET that got no answer fares like the first.
    """
    state = SimpleNamespace(down=False, failed=None)

    async def handle(request: httpx.Request) -> httpx.Response:
        again = request.method == "GET" and state.failed == request.url
        state.failed = None
        if not (state.down or again or hit(request)):
            return await fake.transport.handle_async_request(request)
        if isinstance(how, int):
            fake.fail_next(how)
            return await fake.transport.handle_async_request(request)
        state.failed, state.down = request.url, how == "down"
        if how == "lost":
            await fake.transport.handle_async_request(request)
            raise httpx.ReadError("Connection lost", request=request)
        raise httpx.ConnectError(DOWN, request=request)

    return httpx.MockTransport(handle)


def spoiling(fake: FakeGraph, spoil: Callable[[dict], object]) -> httpx.MockTransport:
    """The fake's transport behind a service that makes something else of a new task.

    ``spoil`` changes the stored copy, steps and links included, just before it is read back.
    """
    made: list[str] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        if made and request.method == "GET" and request.url.path.endswith(made[0]):
            spoil(fake.task(made.pop()))
        response = await fake.transport.handle_async_request(request)
        if request.method == "POST" and request.url.path.endswith("/tasks"):
            made.append(json.loads(response.content)["id"])
        return response

    return httpx.MockTransport(handle)


def copy_named(text: str) -> str:
    """The handle that the answer of a move gives for a copy it left in the target list."""
    return re.search(r" as ([a-z2-9]{5,})[:,.]", text)[1]


def sent(fake: FakeGraph) -> list[tuple[str, str]]:
    return [(request.method, request.path) for request in fake.requests]


def bodies(fake: FakeGraph, method: str = "POST") -> list[dict]:
    """What the requests of ``method`` carried, in the order they arrived."""
    return [request.json for request in fake.requests if request.method == method]


def task_path(list_id: str, task_id: str) -> str:
    return f"/me/todo/lists/{list_id}/tasks/{task_id}"


def titled(fake: FakeGraph, list_id: str, title: str) -> list[str]:
    """The ids of the tasks of a list that carry ``title``."""
    return [task["id"] for task in fake.tasks_in(list_id) if task["title"] == title]


def essence(fake: FakeGraph, task_id: str) -> dict:
    """What a move has to keep of a task, taken from what the fake stores of it."""
    raw = fake.task(task_id)
    task = Task.from_graph(raw, TaskList("", "", "none", False, True), SHANGHAI)
    pattern = None if raw["status"] == "completed" else raw.get("recurrence", {}).get("pattern")
    return {
        "title": raw["title"],
        "body": raw["body"],
        "importance": raw["importance"],
        "categories": raw["categories"],
        "status": raw["status"],
        "due": task.due,
        "start": decode_date(raw.get("startDateTime"), SHANGHAI),
        "reminder": (raw["isReminderOn"], raw.get("reminderDateTime")),
        "completed": task.completed,
        "pattern": pattern and pattern | {"daysOfWeek": sorted(pattern.get("daysOfWeek", []))},
        "steps": [(step["displayName"], step["isChecked"]) for step in raw["checklistItems"]],
        "links": [tuple(link[key] or "" for key in LINK_KEYS) for link in raw["linkedResources"]],
    }


async def handles(
    server: MCPServer, *titles: str, view: str = "open", list: str | None = None
) -> list[str]:
    """The handles find_tasks shows for the tasks with these titles, in this order.

    ``list`` names the list to look in, where a title is not the only one of its kind.
    """
    where = {"list": list} if list else {}
    listing = await ok(server, "find_tasks", view=view, limit=200, **where)
    return [handle_of(listing, title) for title in titles]


async def line_of(server: MCPServer, title: str, view: str = "open", list: str = "Work") -> str:
    """The line find_tasks shows now, among all lists, for the task titled so in ``list``."""
    listing = await ok(server, "find_tasks", view=view, limit=200)
    lines = task_lines(listing)
    [line] = [line for line in lines if f"  {title}  " in line and line.endswith(f"  [{list}]")]
    return line
