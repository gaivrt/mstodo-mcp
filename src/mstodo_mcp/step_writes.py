"""The edit of a task's steps: read them, plan the changes, send them one at a time."""

from collections.abc import Sequence

import httpx

from mstodo_mcp import report, steps
from mstodo_mcp.auth import AuthError
from mstodo_mcp.graph import GraphError
from mstodo_mcp.items import StepRef, StepRename
from mstodo_mcp.model import Step, numbered_steps
from mstodo_mcp.steps import Change, Edited
from mstodo_mcp.todo import LISTS, Todo, gone
from mstodo_mcp.writes import forget, named_tasks

NOTHING = "Nothing to do: give at least one of add, check, uncheck, rename and remove."


async def edit(
    todo: Todo,
    ref: str,
    add: Sequence[str],
    check: Sequence[StepRef],
    uncheck: Sequence[StepRef],
    rename: Sequence[StepRename],
    remove: Sequence[StepRef],
) -> Edited:
    """Edit the steps of the task ``ref`` names; what became of each change, and the steps after.

    The changes go out one at a time, and after the first that fails none is sent. Raises
    ValueError, with nothing changed, for a call that asks for nothing, a task that is unknown
    or gone, and a call that ``steps.plan`` refuses.
    """
    if not (add or check or uncheck or rename or remove):
        raise ValueError(NOTHING)
    [name] = named_tasks(todo, [ref])
    if isinstance(name, str):
        raise ValueError(name)
    handle, (list_id, task_id) = name
    task = f"{LISTS}/{list_id}/tasks/{task_id}"
    url = f"{task}/checklistItems"
    try:
        title = (await todo.graph.request("GET", task)).get("title") or ""
        before = numbered_steps(await todo.graph.get_all(url))
    except GraphError as error:
        if gone(error, reading=True):
            raise ValueError(forget(todo, handle)) from error
        raise
    try:
        changes = steps.plan(before, add, check, uncheck, rename, remove)
    except ValueError as error:  # with the steps as they are, to name them rightly next time
        shown = ["", *steps.block(before)] if before else []
        raise ValueError("\n".join([f"{error} Nothing was changed.", *shown])) from error
    outcomes, stopped = [], False
    for change in changes:
        if not change.method:
            outcomes.append((change, steps.NOT_NEEDED, ""))
        elif stopped:
            outcomes.append((change, steps.SKIPPED, ""))
        else:
            state, why = await _send(todo, url, change)
            stopped = state != steps.DONE
            outcomes.append((change, state, why))
    return Edited(handle, title, tuple(outcomes), await _read_again(todo, handle, url))


async def _send(todo: Todo, url: str, change: Change) -> tuple[str, str]:
    """Send one change; the state it ended in and, unless it is done, why."""
    target = f"{url}/{change.step.id}" if change.step else url
    try:
        await todo.graph.request(change.method, target, json=change.body)
    except GraphError as error:
        # A step that is not there to remove is removed: so answers the second try of a DELETE
        # that Graph carried out but answered with an error after which the client tries again.
        if change.method != "DELETE" or error.status != 404:
            return steps.FAILED, str(error)
    except AuthError as error:
        return steps.FAILED, str(error)
    except httpx.TransportError as error:  # Graph may have got it all the same
        return steps.UNSURE, report.unreachable(error)
    return steps.DONE, ""


async def _read_again(todo: Todo, handle: str, url: str) -> tuple[Step, ...] | str:
    """The steps as they are after the edit, or the line that says why they are not known."""
    try:
        return numbered_steps(await todo.graph.get_all(url))
    except GraphError as error:
        if gone(error, reading=True):
            return forget(todo, handle)
        why = str(error)
    except AuthError as error:
        why = str(error)
    except httpx.TransportError as error:
        why = report.unreachable(error)
    return f"The steps could not be read again: {why} Check them with get_tasks."
