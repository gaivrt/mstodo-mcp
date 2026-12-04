"""The MCP tool that edits the steps of a task; a server in read-only mode is not given it."""

from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult, TextContent
from pydantic import Field

from mstodo_mcp import report, step_writes, steps
from mstodo_mcp.items import StepRef, StepRename
from mstodo_mcp.steps import Edited
from mstodo_mcp.todo import Todo
from mstodo_mcp.tools import reported
from mstodo_mcp.write_tools import WRITE

EDIT_STEPS = (
    "Change the steps (subtasks) of one task in one call: add new ones at the end, check or "
    "uncheck, rename and remove. A step is named by the number get_tasks shows for it or by its "
    "exact text, in any case; every reference means the steps as they are before the call. A "
    "call that names a step that is not there, or that contradicts itself, changes nothing. "
    "Answers with what became of each change and with the steps as they are afterwards, "
    "numbered anew. A removed step cannot be restored, but the answer gives its text: adding "
    "that text again brings the step back, at the end and unchecked."
)
_REFS = "each by the number get_tasks shows for it or by its exact text"


def add_step_tools(server: MCPServer, todo: Todo) -> None:
    """Register the tool that edits steps."""

    @server.tool(
        title="Edit steps", description=EDIT_STEPS, annotations=WRITE, structured_output=False
    )
    async def edit_steps(
        task: Annotated[
            str, Field(description="The task: the handle that find_tasks showed for it.")
        ],
        add: Annotated[
            list[str] | None,
            Field(max_length=50, description="The texts of new steps, added at the end in order."),
        ] = None,
        check: Annotated[
            list[StepRef] | None,
            Field(max_length=50, description=f"The steps to mark as done, {_REFS}."),
        ] = None,
        uncheck: Annotated[
            list[StepRef] | None,
            Field(max_length=50, description=f"The steps to mark as not done, {_REFS}."),
        ] = None,
        rename: Annotated[
            list[StepRename] | None,
            Field(max_length=50, description="New texts for steps, one item per step."),
        ] = None,
        remove: Annotated[
            list[StepRef] | None,
            Field(max_length=50, description=f"The steps to delete, {_REFS}."),
        ] = None,
    ) -> str | CallToolResult:
        with reported():
            edited = await step_writes.edit(
                todo, task, add or (), check or (), uncheck or (), rename or (), remove or ()
            )
        text = _answer(edited)
        states = {state for _, state, _ in edited.outcomes}
        if steps.DONE in states or not states & {steps.FAILED, steps.UNSURE}:
            return text
        # Not one change was made, and one failed: an error, as when no item of a call worked.
        return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)


def _answer(edited: Edited) -> str:
    """The answer of edit_steps: what became of each change, then the steps as they are now."""
    states = [state for _, state, _ in edited.outcomes]
    tally = ", ".join(f"{states.count(state)} {state}" for state in steps.STATES if state in states)
    name = f'{edited.handle} "{report.short(edited.title)}"'
    if steps.UNSURE in states:  # sent again unseen, a step could be added twice
        head = (
            f"Editing the steps of {name} stopped at a change that may or may not have been "
            f"made: {tally}. Before sending anything again, look at the steps as they are now, "
            "below."
        )
    elif steps.FAILED in states:
        head = (
            f"Editing the steps of {name} stopped at a failure: {tally}. "
            "To finish, send the rest again, naming the steps as they are numbered now."
        )
    else:
        head = f"Edited the steps of {name}: {tally}."
    lines = [head, "", "Changes, with the step numbers from before this call:"]
    lines += [": ".join(filter(None, [change.text, *rest])) for change, *rest in edited.outcomes]
    lines.append("")
    if isinstance(edited.after, str):
        lines.append(edited.after)
    else:
        lines += steps.block(edited.after, "Steps now") or ["Steps now: none."]
    removed = [
        f"  {steps.mark(change.step)}"
        for change, state, _ in edited.outcomes
        if change.method == "DELETE" and state == steps.DONE
    ]
    if removed:
        lines += ["", "Removed (to bring one back, add it again by its text):", *removed]
    return "\n".join(lines)
