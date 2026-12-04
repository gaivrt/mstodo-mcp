"""The task writes: tasks created and changed through Graph, with an outcome per item."""

from collections import Counter
from collections.abc import Sequence
from datetime import date

import httpx

from mstodo_mcp import bodies, report, schedule, schedule_report
from mstodo_mcp.auth import AuthError
from mstodo_mcp.graph import GraphError
from mstodo_mcp.ids import UnknownTask
from mstodo_mcp.items import NewTask, TaskUpdate
from mstodo_mcp.model import Task, TaskList
from mstodo_mcp.report import Done, ToCheck
from mstodo_mcp.todo import GONE, LISTS, Todo, gather, gone, match_list

Place = tuple[str, str]  # the id of a list and that of a task in it
Plan = tuple[str, Place, TaskUpdate]  # a handle, where its task is, and what to change on it


async def create(
    todo: Todo, items: Sequence[NewTask], list_ref: str | None, today: date
) -> list[Done | str]:
    """Create ``items`` one after another, each followed by its steps; an outcome per item.

    ``list_ref`` names the list for the items that name none; without it that is the default
    list. Raises ValueError, before anything is created, when that list cannot be told.
    """
    lists = await todo.lists()
    fallback = match_list(lists, list_ref) if list_ref else _default_list(lists)
    outcomes: list[Done | str] = []
    cut = False  # once a request may not have arrived, or the sign-in is lost, no more is sent
    for position, item in enumerate(items, start=1):
        name = report.new_name(position, item.title)
        if cut:
            outcomes.append(report.not_attempted(name))
            continue
        try:  # what cannot work is found before anything is sent for the item
            target = match_list(lists, item.list) if item.list else fallback
            body, steps = bodies.new_task(item, todo.zone, today), bodies.new_steps(item)
            wanted = schedule.new(item, todo.zone, today)
        except ValueError as error:
            outcomes.append(report.not_created(name, error))
            continue
        url = f"{LISTS}/{target.id}/tasks"
        try:
            raw = await todo.graph.request("POST", url, json=body | wanted.fields)
        except (AuthError, GraphError) as error:
            outcomes.append(report.not_created(name, error))
            cut = isinstance(error, AuthError)
            continue
        except httpx.TransportError as error:
            outcomes.append(report.maybe_created(name, error))
            cut = True
            continue
        task = Task.from_graph(raw, target, todo.zone)
        added, error = await add_steps(todo, f"{url}/{task.id}/checklistItems", steps)
        cut = isinstance(error, (AuthError, httpx.TransportError))
        extras = report.extras(added, len(steps), len(item.links or ()), error)
        remark = schedule_report.remark(wanted, task, extras)
        outcomes.append(Done(todo.ids.handle_for(target.id, task.id), task, remark))
    return outcomes


async def update(todo: Todo, updates: Sequence[TaskUpdate], today: date) -> list[Done | str]:
    """Apply ``updates`` at the same time; an outcome per item, in their order.

    An item that cannot work is not sent, and neither is any item of a task that several name.
    """
    named = named_tasks(todo, [item.task for item in updates])
    times = Counter(name[0] for name in named if not isinstance(name, str))
    plans: list[Plan | str] = []
    for name, item in zip(named, updates, strict=True):
        if isinstance(name, str):
            plans.append(name)
        elif times[name[0]] > 1:
            plans.append(f"{name[0]}: {report.TWICE}")
        else:
            try:  # what cannot work is found here, as far as the item shows it by itself
                bodies.task_patch(item, todo.zone, today)
                schedule.change(item, todo.zone, today)
            except ValueError as error:
                plans.append(f"{name[0]}: {error}")
            else:
                plans.append((*name, item))
    return await _send(todo, plans, today)


async def complete(todo: Todo, refs: Sequence[str], reopen: bool, today: date) -> list[Done | str]:
    """Complete the tasks, or reopen them, at the same time; a task named twice counts once."""
    status = "not started" if reopen else "completed"
    named = dict.fromkeys(named_tasks(todo, refs))  # every task once, where it is named first
    plans = [
        name if isinstance(name, str) else (*name, TaskUpdate(task=name[0], status=status))
        for name in named
    ]
    return await _send(todo, plans, today)


async def _send(todo: Todo, plans: Sequence[Plan | str], today: date) -> list[Done | str]:
    """Carry out ``plans`` at the same time; a string among them is a failure found before."""
    if all(isinstance(plan, str) for plan in plans):
        return list(plans)  # nothing to send, so not even the lists are read
    lists = {item.id: item for item in await todo.lists()}

    async def apply(plan: Plan | str) -> Done | str:
        if isinstance(plan, str):
            return plan
        handle, (list_id, task_id), change = plan
        task_list = lists.get(list_id)
        if not task_list:  # without its list the task is gone as well
            return forget(todo, handle)
        url = f"{LISTS}/{list_id}/tasks/{task_id}"
        # reading: nothing that changes the task has been sent yet. cleared: its due date and
        # repetition were taken away, and the request that writes the new ones is still to come.
        old, wanted, reading, cleared = None, None, True, False
        try:
            if bodies.reads_task(change):
                old = Task.from_graph(await todo.graph.request("GET", url), task_list, todo.zone)
            try:
                patch = bodies.task_patch(change, todo.zone, today, old)
                wanted = schedule.change(change, todo.zone, today, old)
            except ValueError as error:  # the task as read rules the change out
                return f"{handle}: {error}"
            patch |= wanted.fields if wanted else {}
            if not patch:  # all that the item gives is so already: no request, the task as read
                return Done(handle, old, schedule_report.remark(wanted, old, schedule_report.SAME))
            reading = False
            if wanted and wanted.clear:
                raw = await todo.graph.request("PATCH", url, json=schedule.CLEAR)
                left = Task.from_graph(raw, task_list, todo.zone)
                if left.due or left.recurrence:
                    return ToCheck(f"{handle}: {schedule_report.not_cleared(left)}")
                cleared = True
            raw = await todo.graph.request("PATCH", url, json=patch)
        except (GraphError, AuthError, httpx.TransportError) as error:
            if isinstance(error, GraphError) and gone(error, reading=reading):
                return forget(todo, handle)
            lost = isinstance(error, httpx.TransportError)  # the request may have arrived
            if wanted and wanted.clear and not reading:
                line = f"{handle}: {schedule_report.cut_short(error, old, wanted, cleared)}"
                return ToCheck(line) if cleared or lost else line  # a refused clear changed nothing
            if lost and reading:
                return f"{handle}: {report.unreachable(error)} {report.UNCHANGED}"
            if lost:
                return ToCheck(f"{handle}: {report.unreachable(error)} {report.UNSURE}")
            return f"{handle}: {error}"
        task = Task.from_graph(raw, task_list, todo.zone)
        done = schedule_report.next_occurrence(task) if change.status == "completed" else ""
        replaced = old.note if old and change.note is not None and old.note != task.note else ""
        return Done(handle, task, schedule_report.remark(wanted, task, done), replaced)

    return await gather(apply, plans)


def named_tasks(todo: Todo, refs: Sequence[str]) -> list[tuple[str, Place] | str]:
    """Per reference the handle of its task and where that is, or the line saying it names none."""
    named: list[tuple[str, Place] | str] = []
    for ref in refs:
        try:
            place = todo.ids.resolve(ref)
        except UnknownTask as unknown:
            named.append(f"{ref}: {unknown}")
        else:
            named.append((todo.ids.handle_for(*place), place))
    return named


def forget(todo: Todo, handle: str, why: str = GONE) -> str:
    """Forget a handle whose task Graph no longer has; the line that says so."""
    todo.ids.forget(handle)
    return f"{handle}: {why}"


async def add_steps(todo: Todo, url: str, steps: Sequence[dict]) -> tuple[int, Exception | None]:
    """Add ``steps`` in order up to the first that fails: how many were added, and that failure."""
    for added, step in enumerate(steps):
        try:
            await todo.graph.request("POST", url, json=step)
        except (AuthError, GraphError, httpx.TransportError) as error:
            return added, error
    return len(steps), None


def _default_list(lists: Sequence[TaskList]) -> TaskList:
    found = [item for item in lists if item.wellknown == "defaultList"]
    if not found:
        raise ValueError("This account shows no default list: say which list to use.")
    return found[0]
