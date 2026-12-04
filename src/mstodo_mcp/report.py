"""The answers of the write tools; for tasks a summary line, then a line per item in order."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

import httpx

from mstodo_mcp import render
from mstodo_mcp.model import Task, TaskList

DELETED = (
    "Each deleted task is shown below as it was; it no longer exists and its handle no longer "
    "works."
)
TWICE = (
    "More than one item of this call names this task, so none of them was applied. "
    "Merge them into one item."
)
UNCHANGED = "The task was not changed: it is safe to try again."
UNSURE = "The task may or may not have been changed: check with get_tasks before trying again."
TO_CHECK = (  # what the summary says after its counts while an item is to check
    "Before sending anything again, read the line of each task to check: its request may or may "
    "not have arrived, or the task was left changed in part, and the line says what to look at."
)
TITLE_SHOWN = 60  # how much of a title is shown where it only names an item


@dataclass(frozen=True)
class Done:
    """An item that worked: the task as Graph returned it after the change."""

    handle: str
    task: Task
    remark: str = ""  # what else there is to say, shown after the task line
    old_note: str = ""  # the note that the change replaced


class ToCheck(str):
    """The line of an item that is neither done nor as it was.

    Its request may or may not have arrived, or the task was left changed in part. Any other
    string among the outcomes is the line of an item that was not done: the task is as it was.
    """


def answer(verb: str, outcomes: Sequence[Done | str], today: date, note: str = "") -> str:
    """The text for a call whose items ended as ``outcomes``: a summary, then a line per item.

    ``verb`` says what was to happen to the tasks: created, updated, completed, reopened or
    deleted. While an item is to check, the summary counts the three kinds and never says that
    nothing was done: the call is not one to send again as it is. ``note`` follows the summary
    when at least one item worked.
    """
    done = [outcome for outcome in outcomes if isinstance(outcome, Done)]
    unsure = sum(isinstance(outcome, ToCheck) for outcome in outcomes)
    failed = len(outcomes) - len(done) - unsure
    if unsure:
        counts = [f"{len(done)} {verb}" if done else "", f"{failed} not {verb}" if failed else ""]
        counts = ", ".join(filter(None, [*counts, f"{unsure} to check"]))
        summary = f"{render.count(len(outcomes), 'task')}: {counts}. {TO_CHECK}"
    elif not done:
        summary = f"No task was {verb}."
    else:
        some = f"{len(done)} of " if failed else ""
        summary = f"{verb.capitalize()} {some}{render.count(len(outcomes), 'task')}."
    if note and done:
        summary = f"{summary} {note}"
    lines = [summary, ""]
    for outcome in outcomes:
        if isinstance(outcome, Done):
            line = render.task_line(outcome.handle, outcome.task, today)
            lines.append(f"{line}  + {outcome.remark}" if outcome.remark else line)
        else:
            lines.append(outcome)
    for outcome in done:
        if outcome.old_note:
            lines += ["", f"Previous note of {outcome.handle}:", outcome.old_note]
    return "\n".join(lines)


def unreachable(error: httpx.TransportError) -> str:
    """That a request got no answer to go by: none at all, or one that says nothing of it."""
    cause = ": ".join(filter(None, [type(error).__name__, str(error)]))
    return f"No valid answer from Microsoft Graph ({cause})."


def short(title: str) -> str:
    """A title where it only says which item is meant: a long one is cut, not given back."""
    title = title.strip()
    return f"{title[:TITLE_SHOWN].rstrip()}…" if len(title) > TITLE_SHOWN else title


def new_name(position: int, title: str) -> str:
    """What an item that was to become a task is called in its line: there is no handle yet."""
    return f'#{position} "{short(title)}"'


def not_created(name: str, why: Exception) -> str:
    return f"{name} was not created: {why}"


def maybe_created(name: str, error: httpx.TransportError) -> ToCheck:
    """The line for a task whose request broke on the way: Graph may have got it all the same."""
    return ToCheck(
        f"{name} may or may not have been created: {unreachable(error)} "
        "Check with find_tasks before creating it again."
    )


def not_attempted(name: str) -> str:
    return f"{name} was not attempted."


def extras(added: int, steps: int, links: int, error: Exception | None = None) -> str:
    """The remark on a new task: how many steps and links it got.

    ``error`` is why step ``added + 1`` was not added, or may not have been; none after it
    was tried.
    """
    counted = render.count(steps, "step") if steps else ""
    if isinstance(error, httpx.TransportError):
        problem = f"may or may not have been added: {unreachable(error)}"
    else:
        problem = f"failed: {error}"
    if error:
        counted = f"{added} of {counted} (step {added + 1} {problem})"
    return ", ".join(filter(None, [counted, render.count(links, "link") if links else ""]))


def list_created(name: str) -> str:
    return f'Created list "{name}".'


def list_renamed(old: str, new: str) -> str:
    return f'Renamed list "{old}" to "{new}".'


def list_kept(task_list: TaskList, count: int, more: bool) -> str:
    """Why a list was not deleted without force: what it holds or may hold, or that it is shared.

    ``count`` tasks were on the first page of it; ``more`` says that Graph names a page after it.
    """
    reasons = []
    if count or more:
        held = (
            f"holds {_held(count, more)}"
            if count
            else "may hold tasks that its first page did not show"
        )
        reasons.append(f"it {held} (open or completed), which would be deleted with it")
    if task_list.is_shared:
        reasons.append("it is shared, so it would be gone for the people it is shared with too")
    return (
        f'The list "{task_list.name}" was not deleted: {", and ".join(reasons)}. '
        "To delete it anyway, call delete_list again with force=true."
    )


def list_deleted(task_list: TaskList, count: int, more: bool) -> str:
    """The answer for a deleted list: that it was empty, or what went with it."""
    if count or more:
        text = (
            f'Deleted the list "{task_list.name}" and everything in it ({_held(count, more)}); '
            "handles of tasks that were in it no longer work."
        )
    else:
        text = f'Deleted the list "{task_list.name}"; it was empty.'
    if task_list.is_shared:
        text += " It was shared: the people it was shared with no longer have it either."
    return text


def list_gone(name: str) -> str:
    return f'The list "{name}" was already gone: nothing was deleted.'


def list_unsure(name: str, done: str, error: httpx.TransportError) -> str:
    """For a request about a list that may or may not have arrived; ``done`` is what it asked."""
    return (
        f'{unreachable(error)} The list "{name}" may or may not have been {done}: '
        "check with list_lists before trying again."
    )


def _held(count: int, more: bool) -> str:
    if not count:  # an empty first page that names a next one
        return "how many tasks is not known"
    return f"{'at least ' if more else ''}{render.count(count, 'task')}"
