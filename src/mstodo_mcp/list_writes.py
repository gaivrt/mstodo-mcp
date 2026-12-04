"""The list writes: a list created or renamed through Graph; a name it cannot get is refused."""

from collections.abc import Iterable

import httpx

from mstodo_mcp import bodies, report
from mstodo_mcp.model import TaskList
from mstodo_mcp.todo import LISTS, Todo, bare_name, match_list


async def create_list(todo: Todo, name: str) -> str:
    """Create a list called ``name``, trimmed; the name as Graph then gives it.

    Raises ValueError, without creating anything, when the name is blank or taken. It also
    raises one when the request to create may or may not have arrived.
    """
    name = free_name(name, await todo.lists())
    try:
        created = await todo.graph.request("POST", LISTS, json=bodies.list_name(name))
    except httpx.TransportError as error:
        raise ValueError(report.list_unsure(name, "created", error)) from error
    return TaskList.from_graph(created).name


async def rename_list(todo: Todo, ref: str, new_name: str) -> tuple[str, str]:
    """Rename the list that ``ref`` names; its old name, and the new one as Graph gives it.

    Raises ValueError, without changing anything, when no one list is meant or the new name is
    blank or one that another list answers to; another form of its own name is fine. It also
    raises one when the request to rename may or may not have arrived.
    """
    lists = await todo.lists()
    target = match_list(lists, ref)
    new_name = free_name(new_name, [item for item in lists if item != target])
    url = f"{LISTS}/{target.id}"
    try:
        renamed = await todo.graph.request("PATCH", url, json=bodies.list_name(new_name))
    except httpx.TransportError as error:
        asked = f'renamed to "{new_name}"'
        raise ValueError(report.list_unsure(target.name, asked, error)) from error
    return target.name, TaskList.from_graph(renamed).name


def free_name(name: str, others: Iterable[TaskList]) -> str:
    """``name`` trimmed; ValueError if it is blank or one of ``others`` already answers to it.

    A list answers to it the way match_list finds a list: it has that name in any case, or the
    same name once the emoji and punctuation around both are left out. Two lists that answer to
    one name could no longer be told apart by it.
    """
    name = name.strip()
    if not name:
        raise ValueError("The name of a list cannot be blank.")
    bare = bare_name(name)  # empty for a name of nothing but emoji, which then matches none
    for other in others:
        if other.name.casefold() == name.casefold() or (bare and bare_name(other.name) == bare):
            raise ValueError(f'A list called "{other.name}" already exists; choose another name.')
    return name
