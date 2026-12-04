"""The move of tasks to another list. Graph has no request for it: copy, check, delete.

A task is never lost on the way: its original is deleted only after the copy was read back and
found to be what the original was. Whatever else happens leaves the original where it was, and
the line of the task says what is left in the other list, if anything.
"""

from collections.abc import Sequence

import httpx

from mstodo_mcp import copies, report
from mstodo_mcp.auth import AuthError
from mstodo_mcp.deletes import remove
from mstodo_mcp.graph import GraphError
from mstodo_mcp.model import Task, TaskList
from mstodo_mcp.repeat import rule_of
from mstodo_mcp.report import Done, ToCheck
from mstodo_mcp.todo import LISTS, Todo, gather, gone, match_list
from mstodo_mcp.writes import add_steps, forget, named_tasks

FAILED = (AuthError, GraphError, httpx.TransportError)  # the ways a request to Graph fails
ENDING = (AuthError, httpx.TransportError)  # those after which nothing more is sent in the call
ALREADY = "nothing was sent: the task is in this list already"
NO_RULE = "the repetition this completed task still carried was not copied"
FROM_FLAGGED = (
    "Not moved: a task of the flagged-emails list stands for a flagged email and stays there. "
    "To have it in another list, create a task there with create_tasks."
)
TO_FLAGGED = (
    "Not moved: the flagged-emails list holds flagged emails only, so no task can be moved "
    "into it. Name another list."
)
ATTACHMENTS = (
    "Not moved: this task has attachments, which this server cannot copy yet. "
    "Move it in the To Do app."
)
REPEATS = (
    "Not moved: this task repeats in a way this server cannot write again: its repetition ends, "
    "or follows a pattern such as the first Monday of every month. Move it in the To Do app."
)
NOT_TRIED = (
    "Not attempted, as the connection or the sign-in failed on a task before it: "
    "this task is as it was."
)
NOT_READ = (
    "Not moved: the task could not be read. {why} Nothing was changed: it is safe to try again."
)
NOT_COPIED = "Not moved: its copy could not be created. {why} Nothing was changed."
MAYBE_COPIED = (
    'May or may not have been copied to the list "{target}". {why} The original is untouched. '
    "Before moving it again, look in that list with find_tasks and delete the copy if it is there."
)
# What was wrong with a copy, which is then deleted again: {problem} in the three lines after.
STEP = "Step {number} could not be copied. {why}"
READ_BACK = "The copy could not be read back to be checked. {why}"
DIFFERENT = (
    "The copy came out different from the original in: {parts}. "
    "This server cannot move this task as it is: move it in the To Do app."
)
TAKEN_BACK = "Not moved. {problem} The copy was deleted again, and the original is untouched."
COPY_LEFT = (
    "Not moved. {problem} The copy could not be deleted again either. {why} It is still in the "
    'list "{target}" as {copy}: delete it with delete_tasks. The original is untouched.'
)
COPY_MAYBE_LEFT = (
    "Not moved. {problem} Whether the copy was deleted again is not known. {why} It may still be "
    'in the list "{target}" as {copy}: delete it with delete_tasks if it is still there. '
    "The original is untouched."
)
IN_BOTH = (
    'Copied to the list "{target}" as {copy}, but the original could not be deleted. {why} The '
    "task is now in both lists, and {handle} still names the original: delete one of the two "
    "with delete_tasks."
)
ORIGINAL_UNSURE = (
    'Copied to the list "{target}" as {copy}. Whether the original was deleted is not known. '
    "{why} Look at {handle} with get_tasks: if it is still there, delete it with delete_tasks; "
    "if it is gone, the move is complete and the task goes by {copy} from now on."
)


async def move(todo: Todo, refs: Sequence[str], list_ref: str) -> list[Done | str]:
    """Move the tasks to the list that ``list_ref`` names, one after another; an outcome each.

    A task named twice counts once. Once a request may not have arrived, or the sign-in is
    lost, the tasks after it are not attempted. Raises ValueError, before anything is sent for
    a task, when the list cannot be told.
    """
    lists = await todo.lists()
    target = match_list(lists, list_ref)
    by_id = {item.id: item for item in lists}
    outcomes: list[Done | str] = []
    ended = False
    for name in dict.fromkeys(named_tasks(todo, refs)):  # every task once, where named first
        if isinstance(name, str):
            outcomes.append(name)
            continue
        handle, (list_id, task_id) = name
        source = by_id.get(list_id)
        if ended:
            outcome = f"{handle}: {NOT_TRIED}"
        elif not source:  # a list takes its tasks with it
            outcome = forget(todo, handle)
        elif source != target and source.wellknown == "flaggedEmails":
            outcome = f"{handle}: {FROM_FLAGGED}"
        elif source != target and target.wellknown == "flaggedEmails":
            outcome = f"{handle}: {TO_FLAGGED}"
        else:
            outcome, ended = await _move_one(todo, handle, source, task_id, target)
        outcomes.append(outcome)
    return outcomes


async def _move_one(
    todo: Todo, handle: str, source: TaskList, task_id: str, target: TaskList
) -> tuple[Done | str, bool]:
    """Move one task to ``target``: its outcome, and whether the call ends with it."""
    url, tasks = f"{LISTS}/{source.id}/tasks/{task_id}", f"{LISTS}/{target.id}/tasks"

    def line(text: str, **named: str) -> str:
        return f"{handle}: {text.format(handle=handle, target=target.name, **named)}"

    try:
        raw = await todo.graph.request("GET", url)
        task = Task.from_graph(raw, source, todo.zone)
        if source == target:
            return Done(handle, task, ALREADY), False
        if task.has_attachments:
            return line(ATTACHMENTS), False
        if task.status != "completed" and task.recurrence and not rule_of(task.recurrence):
            return line(REPEATS), False
        steps, links = await _children(todo, url)
    except FAILED as error:
        if isinstance(error, GraphError) and gone(error, reading=True):
            return forget(todo, handle), False
        return line(NOT_READ, why=_why(error)), isinstance(error, ENDING)
    original = copies.kept(task, raw, steps, links, todo.zone)
    try:
        body = copies.new_copy(task, raw, links, todo.zone)
        made = await todo.graph.request("POST", tasks, json=body)
    except httpx.TransportError as error:  # it may have arrived all the same
        return ToCheck(line(MAYBE_COPIED, why=_why(error))), True
    except (AuthError, GraphError) as error:
        return line(NOT_COPIED, why=_why(error)), isinstance(error, AuthError)
    copy_url = f"{tasks}/{made['id']}"

    async def back(problem: str, error: Exception | None = None) -> tuple[str, bool]:
        """Delete the copy again, in one attempt; ``error`` is the failure that made it unfit."""
        try:
            await remove(todo, copy_url)
        except FAILED as failure:
            text = COPY_MAYBE_LEFT if isinstance(failure, httpx.TransportError) else COPY_LEFT
            own = todo.ids.handle_for(target.id, made["id"])  # the one given names the original
            left = line(text, problem=problem, why=_why(failure), copy=own)
            return ToCheck(left), isinstance(error, ENDING) or isinstance(failure, ENDING)
        return line(TAKEN_BACK, problem=problem), isinstance(error, ENDING)

    added, error = await add_steps(todo, f"{copy_url}/checklistItems", copies.new_steps(steps))
    if error:
        return await back(STEP.format(number=added + 1, why=_why(error)), error)
    try:
        seen = await todo.graph.request("GET", copy_url)
        copy = Task.from_graph(seen, target, todo.zone)
        found = copies.kept(copy, seen, *await _children(todo, copy_url), todo.zone)
    except FAILED as error:
        return await back(READ_BACK.format(why=_why(error)), error)
    if differing := copies.differences(original, found):
        return await back(DIFFERENT.format(parts=", ".join(differing)))
    try:
        await remove(todo, url)
    except FAILED as error:
        text = ORIGINAL_UNSURE if isinstance(error, httpx.TransportError) else IN_BOTH
        own = todo.ids.handle_for(target.id, copy.id)  # the one given still names the original
        return ToCheck(line(text, why=_why(error), copy=own)), isinstance(error, ENDING)
    todo.ids.rebind(handle, target.id, copy.id)  # only now: the original is known to be gone
    carried = task.recurrence and task.status == "completed"
    return Done(handle, copy, NO_RULE if carried else ""), False


async def _children(todo: Todo, url: str) -> list[list[dict]]:
    """The steps and the links of the task at ``url``, each as Graph returns them."""
    kinds = ("checklistItems", "linkedResources")
    return await gather(lambda kind: todo.graph.get_all(f"{url}/{kind}"), kinds)


def _why(error: Exception) -> str:
    """Why a request failed, as a sentence."""
    if isinstance(error, httpx.TransportError):
        return report.unreachable(error)
    return f"{str(error).rstrip('.')}."
