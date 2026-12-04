"""The MCP tools that read: thin functions over the To Do service that answer in plain text."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from typing import Annotated, Literal

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field

from mstodo_mcp import render
from mstodo_mcp.auth import AuthError
from mstodo_mcp.graph import GraphError
from mstodo_mcp.query import paginate, select
from mstodo_mcp.report import unreachable
from mstodo_mcp.todo import Todo

LIST_LISTS = (
    "Show every Microsoft To Do list of the user, one per line, marked when it is the default "
    "list, the flagged-emails list, shared, or owned by someone else. find_tasks takes a list by "
    "its name; an id is shown, and needed, only where two lists share a name."
)
FIND_TASKS = (
    "Find tasks across all Microsoft To Do lists in one call, or in one list. Answers with "
    "today's date in the user's time zone and one line per task: handle, title, what applies of "
    "due date, importance, status, repeats, reminder, note, attachments and #categories, then "
    "the list. Open tasks come by due date, completed ones newest first. View completed shows "
    "only the tasks completed in the last `days` days: raise days when an older one is missing. "
    "Pass handles to get_tasks to read notes, steps and links."
)
GET_TASKS = (
    "Show everything about up to 50 tasks in one call: list, status, due date, reminder, "
    "importance, recurrence, categories, timestamps, numbered steps, links, attachments and the "
    "complete note. A task that cannot be shown gets one line saying why, in its place."
)
View = Literal["open", "today", "overdue", "upcoming", "important", "completed"]
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)


@contextmanager
def reported() -> Iterator[None]:
    """Turn the failures an agent can act on into tool errors that carry their message.

    The SDK shows the message of a ToolError and hides that of any other exception.
    """
    try:
        yield
    except (AuthError, GraphError, ValueError) as error:
        raise ToolError(str(error)) from error
    except httpx.TransportError as error:
        advice = "Check the network connection and try again."
        raise ToolError(f"{unreachable(error)} {advice}") from error


def add_read_tools(server: MCPServer, todo: Todo, today: Callable[[], date]) -> None:
    """Register the tools that only read; ``today`` gives the current date in the user's zone."""

    @server.tool(
        title="List task lists",
        description=LIST_LISTS,
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def list_lists() -> str:
        with reported():
            return render.list_lists(await todo.lists())

    @server.tool(
        title="Find tasks", description=FIND_TASKS, annotations=READ_ONLY, structured_output=False
    )
    async def find_tasks(
        view: Annotated[
            View,
            Field(
                description="Which tasks: open = not completed; today = open and due today or "
                "earlier; overdue = open and due before today; upcoming = open and due after "
                "today, within `days` days; important = open with high importance; completed = "
                "completed today or on one of the last `days` days."
            ),
        ] = "open",
        list: Annotated[
            str | None,
            Field(
                description="Only this list: its name (case, and emoji or punctuation around "
                "the name, do not matter) or its id. Leave out to search every list."
            ),
        ] = None,
        query: Annotated[
            str | None,
            Field(
                description="Words that must all occur in the title, the note or a category of "
                "a task. Case does not matter and a word may be part of a longer one."
            ),
        ] = None,
        category: Annotated[
            str | None,
            Field(description="Only tasks with this category: its whole name, in any case."),
        ] = None,
        days: Annotated[
            int,
            Field(
                ge=1,
                le=3650,
                description="For view upcoming: how many days ahead to look. For view completed: "
                "how many days back, by the day a task was completed on.",
            ),
        ] = 7,
        limit: Annotated[
            int, Field(ge=1, le=200, description="The most tasks to show in one answer.")
        ] = 50,
        cursor: Annotated[
            str | None,
            Field(
                description="To read on: the cursor from the last line of the previous answer, "
                "with every other argument unchanged."
            ),
        ] = None,
    ) -> str:
        with reported():
            now = today()
            only = await todo.resolve_list(list) if list else None
            lists = [only] if only else await todo.lists()
            since = now - timedelta(days=days) if view == "completed" else None
            tasks = await todo.tasks(lists, completed_since=since)
            words = (query or "").split()
            found = select(
                tasks, view=view, today=now, days=days, words=words, category=category or None
            )
            shown, start, after = paginate(found, view, limit, cursor or None)
            filters: dict[str, str | int] = {"view": view}
            if view in ("upcoming", "completed"):  # the two views that days cuts
                filters["days"] = days
            if only:
                filters["list"] = only.name
            if words:
                filters["query"] = " ".join(words)
            if category:
                filters["category"] = category
            return render.find_tasks(
                shown,
                todo.handles(shown),  # only what is shown gets a handle
                filters=filters,
                total=len(found),
                start=start,
                cursor=after,
                today=now,
                zone=todo.zone.key,
                show_list=only is None,
            )

    @server.tool(
        title="Get task details",
        description=GET_TASKS,
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def get_tasks(
        tasks: Annotated[
            list[str],
            Field(
                min_length=1,
                max_length=50,
                description="The tasks, each by the handle that find_tasks showed for it, in "
                "any case.",
            ),
        ],
    ) -> str | CallToolResult:
        with reported():
            results = await todo.details(tasks)
        text = render.get_tasks(results, today())
        if all(isinstance(result, str) for result in results):  # nothing could be shown
            return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)
        return text
