"""The MCP tools that delete for good; a server in read-only mode is not given them."""

from collections.abc import Callable
from datetime import date
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult, ToolAnnotations
from pydantic import Field

from mstodo_mcp import deletes, report
from mstodo_mcp.todo import Todo
from mstodo_mcp.tools import reported
from mstodo_mcp.write_tools import task_answer

DELETE_TASKS = (
    "Delete up to 50 tasks in one call. This is permanent: it cannot be undone through this "
    "server. The steps, links and attachments of a task go with it, and deleting a repeating "
    "task ends its repetition; to finish only the current occurrence, use complete_tasks. "
    "Answers with one line per task in the order given: the task as it was, or why it was not "
    "deleted. The handle of a deleted task no longer works."
)
DELETE_LIST = (
    "Delete a task list. This is permanent and cannot be undone through this server. An empty "
    "list that is not shared is deleted at once. A list that still holds tasks, open or "
    "completed, or that is shared with others is deleted only with force=true, together with "
    "every task in it and for everyone it is shared with; without force the answer says what "
    "the list holds. The default list, the flagged-emails list and lists owned by someone else "
    "are never deleted."
)
DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)


def add_delete_tools(server: MCPServer, todo: Todo, today: Callable[[], date]) -> None:
    """Register the tools that delete; ``today`` gives the current date in the user's zone."""

    @server.tool(
        title="Delete tasks",
        description=DELETE_TASKS,
        annotations=DESTRUCTIVE,
        structured_output=False,
    )
    async def delete_tasks(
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
        now = today()
        with reported():
            outcomes = await deletes.delete_tasks(todo, tasks)
        return task_answer("deleted", outcomes, now, report.DELETED)

    @server.tool(
        title="Delete list",
        description=DELETE_LIST,
        annotations=DESTRUCTIVE,
        structured_output=False,
    )
    async def delete_list(
        list: Annotated[
            str,
            Field(
                description="The list to delete: its name (case, and emoji or punctuation "
                "around the name, do not matter) or its id."
            ),
        ],
        force: Annotated[
            bool,
            Field(
                description="True to delete the list although it holds tasks or is shared: "
                "every task in it is deleted with it."
            ),
        ] = False,
    ) -> str:
        with reported():
            return await deletes.delete_list(todo, list, force)
