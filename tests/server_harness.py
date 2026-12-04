"""Shared helpers for the read-path tests: model builders, a seeded fake Graph, a server on it."""

import itertools
from datetime import UTC, date, datetime, timedelta
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import write_rules
from fake_graph import FakeGraph
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult

from mstodo_mcp.auth import NOT_SIGNED_IN, NotSignedIn
from mstodo_mcp.config import load_config
from mstodo_mcp.graph import Graph
from mstodo_mcp.ids import IdStore
from mstodo_mcp.model import Task
from mstodo_mcp.server import create_server

SHANGHAI = ZoneInfo("Asia/Shanghai")
TODAY = date(2026, 12, 4)  # a Friday
NOW = datetime(2026, 12, 4, 3, 0, tzinfo=UTC)  # Fri 11:00 in Shanghai, Thu 22:00 in New York
EXPENSE_NOTE = "Receipts are in the shared folder.\nAsk Dana for the cost centre."
CONTRACT_HTML = (
    "<html><head><style>p{margin:0}</style></head>"
    "<body><p>Please sign &amp; return by Friday.</p></body></html>"
)
TO_CHECK = (  # what the summary of a write says after its counts while an item is to check
    "Before sending anything again, read the line of each task to check: its request may or may "
    "not have arrived, or the task was left changed in part, and the line says what to look at."
)


def make_task(title: str = "Task", **fields) -> Task:
    """A model task with unremarkable defaults; ``fields`` override them."""
    plain = {
        "id": f"id-{title}",
        "list_id": "list-1",
        "list_name": "Tasks",
        "title": title,
        "status": "notStarted",
        "importance": "normal",
        "due": None,
        "completed": None,
        "reminder": None,
        "recurrence": None,
        "note": "",
        "categories": (),
        "has_attachments": False,
        "created": datetime(2026, 11, 1, 9, 0, tzinfo=SHANGHAI),
        "modified": datetime(2026, 11, 1, 9, 0, tzinfo=SHANGHAI),
    }
    return Task(**(plain | fields))


def wall(text: str, zone: str = "China Standard Time") -> dict:
    """A Graph dateTimeTimeZone for a wall time in ``zone``; a bare date means its midnight."""
    return {"dateTime": text if "T" in text else f"{text}T00:00:00", "timeZone": zone}


def repeating(day: str, kind: str = "daily", zone: str = "China Standard Time", **pattern) -> dict:
    """The fields of a task that is due on ``day`` and repeats from then on, as they are written.

    This is the one shape that real Graph was seen to take as asked: the due date, and a range
    that starts on it and names its zone. ``pattern`` is the rest of the pattern: its interval
    and the days it names.
    """
    span = {"type": "noEnd", "startDate": day, "recurrenceTimeZone": zone}
    rule = {"pattern": {"type": kind, "interval": 1} | pattern, "range": span}
    return {"dueDateTime": wall(day, zone), "recurrence": rule}


def at(text: str) -> datetime:
    """The instant of a Shanghai wall time, for the fake's clock."""
    return datetime.fromisoformat(text).replace(tzinfo=SHANGHAI).astimezone(UTC)


async def graph_request(fake: FakeGraph, method: str, path: str, json: dict | None = None):
    """One request to the fake as another app would send it, not through the server under test."""
    graph = Graph(fake.get_token, transport=fake.transport)
    try:
        return await graph.request(method, path, json=json)
    finally:
        await graph.aclose()


async def seed(fake: FakeGraph) -> SimpleNamespace:
    """Five lists and nine tasks around Fri 2026-12-04 (Shanghai); returns their ids by name."""
    ids = SimpleNamespace()
    ids.default = fake.add_list("Tasks", wellknown="defaultList")
    ids.work = fake.add_list("Work")
    ids.groceries = fake.add_list("🛒 Groceries", shared=True)
    ids.flagged = fake.add_list("Flagged Emails", wellknown="flaggedEmails")
    ids.team = fake.add_list("Team board", shared=True, owner=False)

    fake.now = at("2026-11-20 14:03")
    ids.expense = fake.add_task(
        ids.work,
        "Submit expense report",
        **repeating("2026-12-02", "weekly", daysOfWeek=["monday", "wednesday"]),
        importance="high",
        categories=["Finance", "Urgent"],
        body={"content": EXPENSE_NOTE, "contentType": "text"},
        reminderDateTime=wall("2026-12-02T09:00:00"),
        isReminderOn=True,
    )
    fake.now = at("2026-11-20 14:05")
    fake.add_step(ids.work, ids.expense, "Collect receipts", checked=True)
    fake.now = at("2026-11-20 14:06")
    fake.add_step(ids.work, ids.expense, "Fill in the form")
    fake.add_link(ids.work, ids.expense, url="https://example.com/expenses", name="Expense portal")
    fake.add_attachment(
        ids.work, ids.expense, name="receipt.pdf", size=122_880, content_type="application/pdf"
    )
    fake.now = at("2026-12-01 09:12")  # a later edit, so that "Modified" differs from "Created"
    expense_path = f"/me/todo/lists/{ids.work}/tasks/{ids.expense}"
    await graph_request(fake, "PATCH", expense_path, {"importance": "high"})

    fake.now = at("2026-11-28 10:00")
    ids.dentist = fake.add_task(
        ids.default,
        "Call dentist",
        dueDateTime=wall("2026-12-04"),
        reminderDateTime=wall("2026-12-04T15:00:00"),
        isReminderOn=True,
    )
    ids.passport = fake.add_task(ids.default, "Renew passport", importance="low")
    fake.now = at("2026-11-29 10:00")
    ids.veg = fake.add_task(
        ids.groceries,
        "Order veg box",
        **repeating("2026-12-04", "weekly", daysOfWeek=["friday"]),
    )
    ids.milk = fake.add_task(ids.groceries, "Buy oat milk", dueDateTime=wall("2026-12-05"))
    ids.slides = fake.add_task(
        ids.work,
        "Prepare Q4 slides",
        dueDateTime=wall("2026-12-11"),
        status="inProgress",
        categories=["Finance"],
    )
    ids.roadmap = fake.add_task(
        ids.team,
        "Review roadmap with Dana",
        dueDateTime=wall("2026-12-12"),
        status="waitingOnOthers",
    )
    ids.contract = fake.add_task(ids.flagged, "Re: contract renewal")
    # As the mail left it: the POST of a task makes plain text of an html body.
    fake.task(ids.contract)["body"] = {"content": CONTRACT_HTML, "contentType": "html"}
    fake.now = at("2026-12-03 18:30")
    ids.flights = fake.add_task(ids.default, "Book flights", status="completed")

    fake.now = NOW
    fake.requests.clear()  # tests count what the server sends, not the seeding
    return ids


class StubAuth:
    """All that create_server needs from Auth: tokens, here the fake's."""

    def __init__(self, fake: FakeGraph) -> None:
        self.token = fake.get_token


def serve(
    fake: FakeGraph,
    data_dir: Path,
    *,
    timezone: str = "Asia/Shanghai",
    auth: object | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    read_only: bool = False,
) -> MCPServer:
    """The real server wired to the fake: its tokens, its transport and its clock.

    Whatever it sends passes write_rules.watched first: a request for a due date or a repetition
    that real Graph gets wrong fails the test, whatever else the test looks at.
    """
    env = {
        "MSTODO_CLIENT_ID": "00000000-0000-0000-0000-000000000000",
        "MSTODO_DATA_DIR": str(data_dir),
        "MSTODO_TIMEZONE": timezone,
        "MSTODO_READ_ONLY": "true" if read_only else "false",
    }
    return create_server(
        load_config(env),
        auth or StubAuth(fake),
        transport=write_rules.watched(fake, transport or fake.transport),
        clock=lambda: fake.now,
    )


def ticking(fake: FakeGraph) -> httpx.MockTransport:
    """The fake's transport on a clock that moves: every request takes a second."""

    async def handle(request: httpx.Request) -> httpx.Response:
        fake.now += timedelta(seconds=1)
        return await fake.transport.handle_async_request(request)

    return httpx.MockTransport(handle)


def breaking(fake: FakeGraph, *nth: int, status: int | None = None) -> httpx.MockTransport:
    """The fake's transport on which the requests numbered ``nth`` (from 1) fail.

    With a ``status`` Graph answers them with that error; without one the connection breaks and
    the request never arrives. A GET is tried twice, so only two numbers in a row break one.
    """
    count = itertools.count(1)

    async def handle(request: httpx.Request) -> httpx.Response:
        if next(count) in nth:
            if status is None:
                raise httpx.ConnectError("All connection attempts failed", request=request)
            fake.fail_next(status)
        return await fake.transport.handle_async_request(request)

    return httpx.MockTransport(handle)


def timing_out(fake: FakeGraph, times: int = 1) -> httpx.MockTransport:
    """The fake's transport on which the first DELETE is carried out and then answered 504.

    A gateway that gives up waiting does not undo the request, and the client sends it again:
    the second try meets what the first one did. With ``times`` the first so many DELETEs are
    answered 504, so that with 4 of them the client gives up without an answer to go by.
    """
    unanswered = [504] * times  # for the first DELETEs, once the fake has carried them out

    async def handle(request: httpx.Request) -> httpx.Response:
        response = await fake.transport.handle_async_request(request)
        if request.method == "DELETE" and unanswered:
            return httpx.Response(unanswered.pop(), headers={"Retry-After": "0"})  # no waiting
        return response

    return httpx.MockTransport(handle)


class LapsingAuth:
    """The fake's tokens for the first ``requests`` requests; after them the sign-in is lost."""

    def __init__(self, fake: FakeGraph, requests: int) -> None:
        self._fake, self._left = fake, requests

    def token(self, force_refresh: bool = False) -> str:
        if self._left <= 0:
            raise NotSignedIn(NOT_SIGNED_IN)
        self._left -= 1
        return self._fake.get_token(force_refresh)


def one_at_a_time(monkeypatch) -> None:
    """Make the servers built from now on send one request at a time: in an order to count on."""
    monkeypatch.setattr("mstodo_mcp.server.Graph", partial(Graph, max_concurrency=1))


def misplace(data_dir: Path, list_id: str, task_id: str) -> None:
    """Make the place remembered for a task name ``list_id``, a list the task is not in.

    That is what the server knows of a task that another app has moved since.
    """
    store = IdStore(data_dir / "ids.sqlite3")
    store.handle_for(list_id, task_id)
    store.close()


async def call(server: MCPServer, tool: str, **arguments) -> CallToolResult:
    async with Client(server) as client:
        return await client.call_tool(tool, arguments)


def text_of(result: CallToolResult) -> str:
    """The text of a tool result, which must be exactly one text block and nothing structured."""
    assert result.structured_content is None
    [block] = result.content
    return block.text


async def ok(server: MCPServer, tool: str, **arguments) -> str:
    """Call a tool that must succeed and return its text."""
    result = await call(server, tool, **arguments)
    assert not result.is_error, text_of(result)
    return text_of(result)


async def failed(server: MCPServer, tool: str, **arguments) -> str:
    """Call a tool that must answer with an error result and return its text."""
    result = await call(server, tool, **arguments)
    assert result.is_error, text_of(result)
    return text_of(result)


def task_lines(listing: str) -> list[str]:
    """The task lines of a find_tasks result: what follows the two header lines."""
    sections = listing.split("\n\n")
    return sections[1].splitlines() if len(sections) > 1 else []


def titles(listing: str) -> list[str]:
    return [line.split("  ")[1] for line in task_lines(listing)]


def handle_of(listing: str, title: str) -> str:
    """The handle that a find_tasks result shows for the task titled ``title``."""
    [line] = [line for line in task_lines(listing) if line.split("  ")[1] == title]
    return line.split("  ")[0]
