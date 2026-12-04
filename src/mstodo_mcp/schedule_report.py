"""What the write tools say about the due date and the repetition of a task."""

from datetime import date

import httpx

from mstodo_mcp import render
from mstodo_mcp.model import Task
from mstodo_mcp.repeat import as_input, pattern
from mstodo_mcp.report import UNSURE, unreachable
from mstodo_mcp.schedule import Wanted

SAME = "nothing was sent: the due date and the repetition are as asked already"


def remark(wanted: Wanted | None, task: Task, *more: str) -> str:
    """The remark on ``task`` as Graph returned it after a write that was to make it ``wanted``.

    It says that the due date is not the one given or held but the first day of the rule, and
    what the shapes that are sent should never let happen: that Graph returned another due date
    than the one sent, or a task that repeats where it was not to, or the reverse. ``more``
    are the remarks that follow.
    """
    said = []
    if wanted and wanted.moved:
        said.append(f"due moved to {render.day(wanted.due)}, the first day of the rule")
    asked = wanted and wanted.fields and (wanted.due, bool(wanted.rule))
    if asked and asked != (task.due, bool(task.recurrence)):
        sent = _state(wanted.due, wanted.rule and pattern(wanted.rule, wanted.due))
        said.append(
            f"Graph returned ({_had(task)}) where ({sent}) was sent: check the task with get_tasks"
        )
    return "; ".join(filter(None, [*said, *more]))


def next_occurrence(task: Task) -> str:
    """The remark on a task that was to be completed, if it came back open: it repeats."""
    if task.status == "completed":
        return ""
    due = f"; next due {render.day(task.due)}" if task.due else ""
    return f"completed this occurrence{due}"


def not_cleared(left: Task) -> str:
    """The line for an item whose clear Graph answered with ``left``, a task that still has one."""
    return (
        "Graph was asked to remove the due date and the repetition of this task, to make way for "
        f"the new ones, and answered with a task that still shows: {_had(left)}. Nothing more "
        "was sent, so nothing else of this item was applied: check the task with get_tasks."
    )


def cut_short(error: Exception, old: Task, wanted: Wanted, cleared: bool) -> str:
    """The line for an item that clears before it writes, when one of the two requests failed.

    ``old`` is the task as it was read. ``cleared`` says that the clear worked, so that the task
    is without what it had; the line then names the values that finish the change.
    """
    repeat = as_input(wanted.rule) if wanted.rule else "none"
    again = f'due: "{wanted.due.isoformat()}" and repeat: "{repeat}"'
    unsure = isinstance(error, httpx.TransportError)
    if not cleared:
        if not unsure:
            return str(error)  # the clear was refused: nothing changed
        return (
            f"{unreachable(error)} {UNSURE} It was the request that removes the due date and "
            f"the repetition this task has ({_had(old)}) to make way for the new ones, and "
            f"nothing else of this item was sent: when trying again, give {again}, which is "
            "right whether they were removed or not."
        )
    removed = (
        f"The due date and the repetition this task had ({_had(old)}) were removed to make way "
        "for the new ones, and the request that writes those, with the rest of this item,"
    )
    if unsure:
        return (
            f"{removed} may or may not have been written: check with get_tasks. "
            f"{unreachable(error)} If it was not written, send this item again with {again}."
        )
    return (
        f"{removed} failed, so none of that was applied. To finish the change, send this item "
        f"again with {again}. The failure: {error}"
    )


def _had(task: Task) -> str:
    return _state(task.due, task.recurrence and task.recurrence["pattern"])


def _state(due: date | None, held: dict | None) -> str:
    """A due date and a recurrence pattern in words: ``due Fri 2026-12-04, not repeating``."""
    how = f"repeating {render.repeats(held)}" if held else "not repeating"
    return f"{f'due {render.day(due)}' if due else 'no due date'}, {how}"
