"""The MCP tools that change something; a server in read-only mode is not given them."""

from collections.abc import Callable
from datetime import date
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field

from mstodo_mcp import list_writes, moves, report, writes
from mstodo_mcp.items import NewTask, TaskUpdate
from mstodo_mcp.report import Done
from mstodo_mcp.todo import Todo
from mstodo_mcp.tools import reported

CREATE_TASKS = (
    "Create up to 50 Microsoft To Do tasks in one call, in the order given; each may have its "
    "own list, note, due date, reminder, importance, categories, steps, links and repetition. "
    "Answers with one line per task in that order: the new task with its handle, or why it was "
    "not created. Each task succeeds or fails on its own; nothing is rolled back."
)
UPDATE_TASKS = (
    "Change up to 50 tasks in one call. Each item names a task by its handle and gives only the "
    "fields to change: title, note, due date, reminder, importance, categories, status or "
    "repetition; the rest stays as it is. Answers with one line per item in the order given: "
    "the task after the change, or why it was not changed. Each item succeeds or fails on its "
    "own."
)
COMPLETE_TASKS = (
    "Mark up to 50 tasks as completed in one call, or with reopen as not started again. Answers "
    "with one line per task: the task after the change, or why it was not changed. A repeating "
    "task stays open and moves on to its next due date, which its line then says."
)
MOVE_TASKS = (
    "Move up to 50 tasks to another list in one call. Graph cannot move a task, so each one is "
    "copied to the list, the copy is checked against the original, and only then the original "
    "is deleted. Kept are title, note, importance, categories, status, due, start and completion "
    "date, reminder, repetition, steps, links, and the handle, which names the task in its new "
    "list. Not kept are the creation time, the times its steps were checked, the repetition of "
    "a completed task, the time left on a reminder that is switched off, data that other apps "
    "stored on the task, and its place in My Day and in the order of its list, which Graph does "
    "not show. Refused are a task with attachments, one whose repetition ends or follows a "
    "pattern such as the first Monday of every month, and any move into or out of the "
    "flagged-emails list; a task whose copy comes out different from it is not moved either. "
    "Answers with one line per task in the order given: the moved task, why it was not moved, "
    "or what is left to check where a move stopped half way. A move takes about ten requests "
    "per task, so a call with many tasks takes a while."
)
SAME_NAME = (  # when a list already answers to a name: the rule of list_writes.free_name
    "the same name in any case, or the same once the emoji and punctuation around both are left out"
)
CREATE_LIST = (
    f"Create a new, empty task list. A name that a list already answers to is refused: {SAME_NAME}."
)
RENAME_LIST = (
    "Give a task list a new name; its tasks and their handles stay as they are. A name that "
    f"another list already answers to is refused: {SAME_NAME}."
)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)


def add_write_tools(server: MCPServer, todo: Todo, today: Callable[[], date]) -> None:
    """Register the tools that write; ``today`` gives the current date in the user's zone."""

    @server.tool(
        title="Create tasks", description=CREATE_TASKS, annotations=WRITE, structured_output=False
    )
    async def create_tasks(
        tasks: Annotated[
            list[NewTask],
            Field(min_length=1, max_length=50, description="The tasks to create, in this order."),
        ],
        list: Annotated[
            str | None,
            Field(
                description="The list for the tasks that name none: its name (case, and emoji "
                "or punctuation around the name, do not matter) or its id. Left out, the "
                "user's default list."
            ),
        ] = None,
    ) -> str | CallToolResult:
        now = today()
        with reported():
            outcomes = await writes.create(todo, tasks, list, now)
        return task_answer("created", outcomes, now)

    @server.tool(
        title="Update tasks", description=UPDATE_TASKS, annotations=WRITE, structured_output=False
    )
    async def update_tasks(
        updates: Annotated[
            list[TaskUpdate],
            Field(min_length=1, max_length=50, description="The changes, one item per task."),
        ],
    ) -> str | CallToolResult:
        now = today()
        with reported():
            outcomes = await writes.update(todo, updates, now)
        return task_answer("updated", outcomes, now)

    @server.tool(
        title="Complete tasks",
        description=COMPLETE_TASKS,
        annotations=WRITE,  # not idempotent: completed again, a repeating task moves on again
        structured_output=False,
    )
    async def complete_tasks(
        tasks: Annotated[
            list[str],
            Field(
                min_length=1,
                max_length=50,
                description="The tasks, each by the handle that find_tasks showed for it, in "
                "any case.",
            ),
        ],
        reopen: Annotated[
            bool,
            Field(description="True to mark the tasks as not started again, not as completed."),
        ] = False,
    ) -> str | CallToolResult:
        now = today()
        with reported():
            outcomes = await writes.complete(todo, tasks, reopen, now)
        return task_answer("reopened" if reopen else "completed", outcomes, now)

    @server.tool(
        title="Move tasks", description=MOVE_TASKS, annotations=WRITE, structured_output=False
    )
    async def move_tasks(
        tasks: Annotated[
            list[str],
            Field(
                min_length=1,
                max_length=50,
                description="The tasks, each by the handle that find_tasks showed for it, in "
                "any case.",
            ),
        ],
        to_list: Annotated[
            str,
            Field(
                description="The list to move them to: its name (case, and emoji or punctuation "
                "around the name, do not matter) or its id."
            ),
        ],
    ) -> str | CallToolResult:
        with reported():
            outcomes = await moves.move(todo, tasks, to_list)
        return task_answer("moved", outcomes, today())

    @server.tool(
        title="Create list", description=CREATE_LIST, annotations=WRITE, structured_output=False
    )
    async def create_list(
        name: Annotated[str, Field(description="The name of the new list.")],
    ) -> str:
        with reported():
            return report.list_created(await list_writes.create_list(todo, name))

    @server.tool(
        title="Rename list", description=RENAME_LIST, annotations=WRITE, structured_output=False
    )
    async def rename_list(
        list: Annotated[
            str,
            Field(
                description="The list to rename: its name (case, and emoji or punctuation "
                "around the name, do not matter) or its id."
            ),
        ],
        new_name: Annotated[str, Field(description="The name the list gets.")],
    ) -> str:
        with reported():
            return report.list_renamed(*await list_writes.rename_list(todo, list, new_name))


def task_answer(
    verb: str, outcomes: list[Done | str], today: date, note: str = ""
) -> str | CallToolResult:
    """The answer of a task tool; an error result only when not one item worked."""
    text = report.answer(verb, outcomes, today, note)
    if any(isinstance(outcome, Done) for outcome in outcomes):
        return text
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)
