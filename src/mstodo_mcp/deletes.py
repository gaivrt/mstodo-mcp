"""The deletions: tasks and a list removed through Graph for good."""

from collections.abc import Sequence

import httpx

from mstodo_mcp import report
from mstodo_mcp.auth import AuthError
from mstodo_mcp.graph import GraphError
from mstodo_mcp.model import Task
from mstodo_mcp.report import Done, ToCheck
from mstodo_mcp.todo import LISTS, PAGE_SIZE, Todo, gather, gone
from mstodo_mcp.writes import Place, forget, named_tasks

ALREADY_GONE = "This task was already gone: there was nothing to delete."
NOT_DELETED = "The task was not deleted: it is safe to try again."
MAYBE_DELETED = (
    "The task may or may not have been deleted: check with get_tasks before trying again."
)
BUILT_IN = {"defaultList": "the default list", "flaggedEmails": "the flagged-emails list"}


async def delete_tasks(todo: Todo, refs: Sequence[str]) -> list[Done | str]:
    """Delete the tasks at the same time; an outcome per task, a task named twice counting once.

    A task that was deleted comes back as it was read just before, and its handle is forgotten.
    """
    named = list(dict.fromkeys(named_tasks(todo, refs)))  # every task once, where named first
    if all(isinstance(name, str) for name in named):
        return named  # nothing to delete, so not even the lists are read
    lists = {item.id: item for item in await todo.lists()}

    async def delete(name: tuple[str, Place] | str) -> Done | str:
        if isinstance(name, str):
            return name
        handle, (list_id, task_id) = name
        task_list = lists.get(list_id)
        if not task_list:  # a list takes its tasks with it
            return forget(todo, handle, ALREADY_GONE)
        url = f"{LISTS}/{list_id}/tasks/{task_id}"
        reading = True  # nothing has been sent yet that deletes the task
        try:
            task = Task.from_graph(await todo.graph.request("GET", url), task_list, todo.zone)
            reading = False
            await remove(todo, url)
        except GraphError as error:
            if error.status == 404:  # from the GET: nothing was read, so nothing can be shown
                return forget(todo, handle, ALREADY_GONE)
            # A 400 for a task that is not in that list: it may be in another one now.
            return forget(todo, handle) if gone(error, reading=reading) else f"{handle}: {error}"
        except AuthError as error:
            return f"{handle}: {error}"
        except httpx.TransportError as error:
            if reading:
                return f"{handle}: {report.unreachable(error)} {NOT_DELETED}"
            return ToCheck(f"{handle}: {report.unreachable(error)} {MAYBE_DELETED}")
        todo.ids.forget(handle)
        return Done(handle, task)

    return await gather(delete, named)


async def delete_list(todo: Todo, ref: str, force: bool) -> str:
    """Delete the list that ``ref`` names with all its tasks; the sentence that says so.

    Raises ValueError, with nothing deleted, for a list that is never deleted here (a built-in
    one, or one that someone else owns) and, without ``force``, for one that is shared or not
    seen to be empty. It also raises one when the request to delete may or may not have arrived.
    """
    target = await todo.resolve_list(ref)
    if target.wellknown != "none":
        kind = BUILT_IN.get(target.wellknown, "a built-in list")
        raise ValueError(f'"{target.name}" is {kind} of To Do and cannot be deleted.')
    if not target.is_owner:
        raise ValueError(
            f'"{target.name}" belongs to someone else and cannot be deleted from here. '
            "To be rid of it, leave the list in the To Do app."
        )
    url = f"{LISTS}/{target.id}"
    try:
        # One page tells whether the list is empty: it holds no task and names no next page. A
        # long list is not read to its end for that.
        page = await todo.graph.request("GET", f"{url}/tasks", params={"$top": PAGE_SIZE})
        count, more = len(page["value"]), "@odata.nextLink" in page
        if not force and (count or more or target.is_shared):
            raise ValueError(report.list_kept(target, count, more))
        try:
            await remove(todo, url)
        except httpx.TransportError as error:
            raise ValueError(report.list_unsure(target.name, "deleted", error)) from error
    except GraphError as error:
        if error.status != 404:
            raise
        return report.list_gone(target.name)  # the GET found no such list
    return report.list_deleted(target, count, more)


async def remove(todo: Todo, url: str) -> None:
    """DELETE what was read a moment ago; a 404 means that it is gone now, which is as good.

    That is how Graph answers the second try of a DELETE that it carried out but answered with
    an error after which the client tries again (503 or 504).
    """
    try:
        await todo.graph.request("DELETE", url)
    except GraphError as error:
        if error.status != 404:
            raise
