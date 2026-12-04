"""The MCP server for one account: what it tells agents, how it is wired, how it is started."""

import logging
import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime
from importlib.metadata import version

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.types import Icon

from mstodo_mcp.account import NO_CLIENT_ID, add_account_tool
from mstodo_mcp.auth import Auth, AuthError
from mstodo_mcp.config import Config, load_config
from mstodo_mcp.dates import user_zone
from mstodo_mcp.delete_tools import add_delete_tools
from mstodo_mcp.graph import Graph
from mstodo_mcp.ids import IdStore
from mstodo_mcp.step_tools import add_step_tools
from mstodo_mcp.todo import Todo
from mstodo_mcp.tools import add_read_tools
from mstodo_mcp.write_tools import add_write_tools

READING = """\
Microsoft To Do for the user's personal Microsoft account: task lists and the tasks in them.

- find_tasks covers every list in one call, so never loop over lists. Choose a view (open, \
today, overdue, upcoming, important, completed) and narrow it with list, query or category. \
Every result starts with today's date in the user's time zone; all dates and times are in that \
zone.
- Each task line starts with a short handle such as "hcjj4". Handles come from find_tasks and \
stay the same across calls and sessions.
- get_tasks takes up to 50 handles and returns everything about each task: the complete note, \
numbered steps, links and attachments. find_tasks only marks that a task has a note.
- Lists are addressed by display name, in any case and without the emoji around it. list_lists \
shows them all, with an id only where two lists share a name; pass that id in place of the name."""
WRITING = """\
- create_tasks, update_tasks, complete_tasks, move_tasks and delete_tasks take up to 50 items \
in one call, so never call them once per task. They answer with one line per item in the order \
given: the task with its handle, or why that item failed; the others still go through.
- A due date is YYYY-MM-DD, today, tomorrow or +Nd; a reminder adds a time, as in \
"2026-12-09 18:30" or "tomorrow 09:00". In update_tasks the word none removes a due date, a \
reminder or a repetition.
- In update_tasks, note replaces the whole note and append_note adds a line to it. Steps are \
changed with edit_steps.
- A new task goes to the list it names, else to the default list. create_list, rename_list and \
delete_list take display names too.
- This server cannot undo a deletion."""
READ_ONLY = "- This server is read-only: it shows lists and tasks and cannot change them."
SIGN_IN = """\
- If a tool answers "Not signed in", call account with action="login" or ask the user to run \
`mstodo-mcp login` in a terminal, then call the tool again."""


def instructions(read_only: bool) -> str:
    """What the server tells an agent: how to read, then how to write or that it cannot."""
    return "\n".join([READING, READ_ONLY if read_only else WRITING, SIGN_IN])


def utc_now() -> datetime:
    return datetime.now(UTC)


# A white check mark on a blue square, as an SVG: what a client shows for this server.
ICON = (
    "data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIH"
    "ZpZXdCb3g9IjAgMCA2NCA2NCI+PHJlY3Qgd2lkdGg9IjY0IiBoZWlnaHQ9IjY0IiByeD0iMTQiIGZpbG"
    "w9IiMyNTY0Y2YiLz48cGF0aCBkPSJNMTcgMzNsMTAgMTAgMjAtMjIiIGZpbGw9Im5vbmUiIHN0cm9rZT"
    "0iI2ZmZiIgc3Ryb2tlLXdpZHRoPSI3IiBzdHJva2UtbGluZWNhcD0icm91bmQiIHN0cm9rZS1saW5lam"
    "9pbj0icm91bmQiLz48L3N2Zz4="
)


def create_server(
    config: Config,
    auth,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> MCPServer:
    """The server for the account that ``auth`` signs in.

    The task tools use only ``auth.token(force_refresh)``, the account tool the rest of it;
    ``transport`` and ``clock`` (the current moment, zone-aware) are there for tests.
    """

    def token(force_refresh: bool = False) -> str:
        if not config.client_id:  # read when the server starts: a later login does not reach it
            raise AuthError(f"Not signed in: {NO_CLIENT_ID}")
        return auth.token(force_refresh)

    todo = Todo(
        Graph(token, transport=transport), IdStore(config.ids_path), user_zone(config.timezone)
    )

    def today() -> date:
        return clock().astimezone(todo.zone).date()

    server = MCPServer(
        "mstodo",
        title="Microsoft To Do",
        instructions=instructions(config.read_only),
        version=version("mstodo-mcp"),
        icons=[Icon(src=ICON, mime_type="image/svg+xml", sizes=["any"])],
    )
    add_read_tools(server, todo, today)
    if not config.read_only:
        add_write_tools(server, todo, today)
        add_step_tools(server, todo)
        add_delete_tools(server, todo, today)
    add_account_tool(server, config, auth, todo)
    return server


def local_server() -> MCPServer:
    """The server for the configuration and the account of this machine.

    Raises ValueError or OSError when that configuration cannot be used.
    """
    config = load_config()
    try:
        return create_server(config, Auth(config))
    except sqlite3.Error as error:  # the file of the id store: not a database, or locked
        raise OSError(f"Cannot open the task handles in {config.ids_path}: {error}") from error


def run(server: MCPServer, http_port: int | None = None) -> None:
    """Serve over stdio until the client hangs up, or over HTTP on ``http_port`` of this machine.

    The HTTP endpoint is http://127.0.0.1:<port>/mcp and has no sign-in of its own: whatever
    puts it on a network (a reverse proxy) has to keep strangers out.
    """
    # The SDK sets logging to INFO, where httpx writes a line to stderr for every request.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if http_port is None:
        server.run(transport="stdio")
    else:
        server.run(
            transport="streamable-http", port=http_port, stateless_http=True, json_response=True
        )
