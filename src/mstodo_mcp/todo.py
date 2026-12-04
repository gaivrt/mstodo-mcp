"""The To Do service: lists, tasks and task details from Graph, as model values."""

import re
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from zoneinfo import ZoneInfo

import anyio

from mstodo_mcp.graph import Graph, GraphError
from mstodo_mcp.ids import IdStore, UnknownTask
from mstodo_mcp.model import (
    Attachment,
    Link,
    Task,
    TaskDetails,
    TaskList,
    numbered_steps,
    shared_names,
)

LISTS = "/me/todo/lists"
PAGE_SIZE = 100  # tasks per page; the links to the next pages keep it, and the filter
GONE = (
    "This task no longer exists (deleted or moved in another app?). "
    "Run find_tasks to look it up again."
)
NOT_IN_LIST = "Parent folder specified does not contain"  # Graph: the task is not in that list


@dataclass(frozen=True)
class Todo:
    graph: Graph
    ids: IdStore
    zone: ZoneInfo  # the user's zone, which every date and time is decoded into

    async def lists(self) -> list[TaskList]:
        """Every list of the account, from the delta endpoint: the plain one can leave some out."""
        raw = await self.graph.get_all(f"{LISTS}/delta")
        return [TaskList.from_graph(item) for item in raw if "@removed" not in item]

    async def resolve_list(self, ref: str) -> TaskList:
        """The list that ``ref`` names; a ValueError names the candidates when it is not one."""
        return match_list(await self.lists(), ref)

    async def tasks(
        self, lists: Sequence[TaskList], *, completed_since: date | None = None
    ) -> list[Task]:
        """The open tasks of ``lists``, or the ones completed since a day; in Graph's order.

        A completion is stamped with a UTC value, which can be of the day before the day the
        task was completed on in the user's zone. So Graph is asked for one day more, and the
        caller cuts on ``Task.completed``.
        """
        condition = "status ne 'completed'"
        if completed_since:
            day = completed_since - timedelta(days=1)
            condition = f"status eq 'completed' and completedDateTime/dateTime ge '{day}T00:00:00'"

        async def tasks_of(task_list: TaskList) -> list[Task]:
            url = f"{LISTS}/{task_list.id}/tasks"
            raw = await self.graph.get_all(url, params={"$filter": condition, "$top": PAGE_SIZE})
            return [Task.from_graph(item, task_list, self.zone) for item in raw]

        return [task for found in await gather(tasks_of, lists) for task in found]

    def handles(self, tasks: Iterable[Task]) -> list[str]:
        """The short handles of ``tasks`` in order; new ones are registered in one go."""
        return self.ids.handles_for([(task.list_id, task.id) for task in tasks])

    async def details(self, refs: Sequence[str]) -> list[TaskDetails | str]:
        """Full detail per handle or task id, in order; a string says why a task has none."""
        places: list[tuple[str, str] | str] = []
        for ref in refs:
            try:
                places.append(self.ids.resolve(ref))
            except UnknownTask as unknown:
                places.append(f"{ref}: {unknown}")
        known = [place for place in places if not isinstance(place, str)]
        if not known:
            return places
        lists = {item.id: item for item in await self.lists()}
        handles = dict(zip(known, self.ids.handles_for(known), strict=True))

        async def detail(place: tuple[str, str] | str) -> TaskDetails | str:
            if isinstance(place, str):
                return place
            handle, task_list = handles[place], lists.get(place[0])
            try:
                if task_list:  # without its list the task is gone as well
                    return await self._fetch(handle, task_list, place[1])
            except GraphError as error:
                if not gone(error, reading=True):
                    return f"{handle}: {error}"  # the task may well be there: its handle stays
            self.ids.forget(handle)
            return f"{handle}: {GONE}"

        return await gather(detail, places)

    async def _fetch(self, handle: str, task_list: TaskList, task_id: str) -> TaskDetails:
        url = f"{LISTS}/{task_list.id}/tasks/{task_id}"
        raw = await self.graph.request("GET", url)
        kinds = ["checklistItems", "linkedResources"]
        kinds += ["attachments"] if raw.get("hasAttachments") else []  # spares a request
        steps, links, *rest = await gather(lambda kind: self.graph.get_all(f"{url}/{kind}"), kinds)
        return TaskDetails(
            handle=handle,
            task=Task.from_graph(raw, task_list, self.zone),
            steps=numbered_steps(steps),
            links=tuple(Link.from_graph(item) for item in links),
            attachments=tuple(Attachment.from_graph(item) for found in rest for item in found),
        )


def gone(error: GraphError, *, reading: bool) -> bool:
    """Whether Graph's answer to a request for one task means that the task is not there.

    A deleted task is a 404. A task that is not in the list it is addressed through is a 400
    with a message of its own, and an id that is not one is a 400 in the words Graph has for
    any bad request. So when ``reading``, with nothing sent but the address, every 400 counts;
    after a write only the first, since the other may be about what was sent.
    """
    if error.status == 400:
        return reading or NOT_IN_LIST in error.message
    return error.status == 404


def match_list(lists: Sequence[TaskList], ref: str) -> TaskList:
    """The one list that ``ref`` names: by id, by name in any case, or by its undecorated name.

    The last lets ``groceries`` find ``🛒 Groceries``. Raises ValueError naming the candidates
    when no list or more than one matches.
    """
    matches = [item for item in lists if item.id == ref]
    matches = matches or [item for item in lists if item.name.casefold() == ref.casefold()]
    if not matches and (bare := bare_name(ref)):
        matches = [item for item in lists if bare_name(item.name) == bare]
    if len(matches) == 1:
        return matches[0]
    clashing = shared_names(lists)

    def name(item: TaskList) -> str:
        return f"{item.name} (id: {item.id})" if item.name.casefold() in clashing else item.name

    if matches:
        raise ValueError(
            f'"{ref}" matches more than one list: {", ".join(map(name, matches))}. '
            "Pass the id where one is shown, or else the full name."
        )
    raise ValueError(f'No list matches "{ref}". Lists: {", ".join(map(name, lists))}.')


def bare_name(name: str) -> str:
    """``name`` casefolded, without the emoji, spaces and punctuation around it."""
    return re.sub(r"^[\W_]+|[\W_]+$", "", name.casefold())


async def gather[T, R](function: Callable[[T], Awaitable[R]], items: Iterable[T]) -> list[R]:
    """Call ``function`` on every item at the same time; the results in the order of the items.

    The first failure cancels the rest and is raised as itself, not inside an ExceptionGroup.
    """
    items = list(items)
    results: list = [None] * len(items)

    async def run(position: int, item: T) -> None:
        results[position] = await function(item)

    try:
        async with anyio.create_task_group() as group:
            for position, item in enumerate(items):
                group.start_soon(run, position, item)
    except ExceptionGroup as failures:
        raise failures.exceptions[0] from None
    return results
