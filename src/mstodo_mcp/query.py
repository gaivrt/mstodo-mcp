"""Which tasks a find_tasks call matches, in which order, and one page of them: pure functions."""

import re
import zlib
from collections.abc import Iterable, Sequence
from datetime import date, timedelta

from mstodo_mcp.model import Task

VIEWS = ("open", "today", "overdue", "upcoming", "important", "completed")
_IMPORTANCE = {"high": 0, "normal": 1, "low": 2}
_NO_DUE = date.max.toordinal() + 1  # a task without a due date comes after every date
_CURSOR = re.compile(r"\d{1,10}(-\d{1,10}){2,3}", re.ASCII)  # a place, then a checksum
_RESTART = "Call find_tasks again without cursor to start from the first task."


def select(
    tasks: Iterable[Task],
    *,
    view: str,
    today: date,
    days: int = 7,
    words: Sequence[str] = (),
    category: str | None = None,
) -> list[Task]:
    """The tasks of ``view`` that contain every word and carry ``category``, in display order.

    ``days`` is how far view upcoming looks ahead, and how far view completed looks back.

    Open tasks come by due date (none last), then importance, then creation; completed ones by
    completion and then modification, newest first. A time counts to the whole second, so that
    the order is the same whether Graph gives a stamp with its fraction or without. The id
    settles what is still equal.
    """
    if view not in VIEWS:
        raise ValueError(f'Unknown view "{view}". Views: {", ".join(VIEWS)}.')
    found = [
        task
        for task in tasks
        if _in_view(task, view, today, days) and _matches(task, words, category)
    ]
    completed = view == "completed"
    return sorted(found, key=lambda task: (_place(task, completed), task.id), reverse=completed)


def paginate(
    tasks: list[Task], view: str, limit: int, cursor: str | None = None
) -> tuple[list[Task], int, str | None]:
    """One page of ``tasks``, which ``select`` put in the order of ``view``.

    Returns the page, the offset it starts at, and the cursor for the page after it, which is
    None on the last page. A cursor names a place by value: the page starts right after the task
    the cursor was made from while that task stands where it stood, and otherwise at the first
    task that stands there or after. So no task that sorts after the cursor is skipped, and one
    is shown again only when it stands exactly where a last task stood that is gone.

    Raises ValueError for a cursor that cannot be read, or that comes from the other order.
    """
    completed = view == "completed"
    start = 0
    if cursor is not None:
        wanted = _read(cursor, completed)
        marks = [_mark(task, completed) for task in tasks]
        if wanted in marks:
            start = marks.index(wanted) + 1
        else:  # that task is gone or stands elsewhere now
            place = wanted[:-1]
            reached = [mark[:-1] <= place if completed else mark[:-1] >= place for mark in marks]
            start = reached.index(True) if True in reached else len(tasks)
    shown = tasks[start : start + limit]
    more = start + len(shown) < len(tasks)
    after = "-".join(map(str, _mark(shown[-1], completed))) if more else None
    return shown, start, after


def _in_view(task: Task, view: str, today: date, days: int) -> bool:
    if view == "completed":  # on one of the last ``days`` days, or today
        since = today - timedelta(days=days)
        return task.status == "completed" and task.completed is not None and task.completed >= since
    if task.status == "completed":
        return False
    if view == "open":
        return True
    if view == "important":
        return task.importance == "high"
    first, last = {
        "today": (date.min, today),
        "overdue": (date.min, today - timedelta(days=1)),
        "upcoming": (today + timedelta(days=1), today + timedelta(days=days)),
    }[view]
    return task.due is not None and first <= task.due <= last


def _matches(task: Task, words: Sequence[str], category: str | None) -> bool:
    if category is not None:
        # By its name, or as a task line shows it: with one # before the name.
        wanted = {category.casefold(), category.removeprefix("#").casefold()}
        if wanted.isdisjoint(map(str.casefold, task.categories)):
            return False
    # Joined by a line break, which no word contains, so that no word spans two fields. The
    # categories stand as they are shown, so that a word with its # finds them too.
    shown = (f"#{name}" for name in task.categories)
    text = "\n".join([task.title, task.note, *shown]).casefold()
    return all(word.casefold() in text for word in words)


def _place(task: Task, completed: bool) -> tuple[int, ...]:
    """Where a task stands in its order, in whole numbers; its id is not part of that."""
    if completed:
        return (task.completed or date.min).toordinal(), int(task.modified.timestamp())
    due = task.due.toordinal() if task.due else _NO_DUE
    return due, _IMPORTANCE.get(task.importance, 1), int(task.created.timestamp())


def _mark(task: Task, completed: bool) -> tuple[int, ...]:
    """What a cursor holds of a task: its place, then a checksum that stands for its id."""
    return *_place(task, completed), zlib.crc32(task.id.encode())


def _read(cursor: str, completed: bool) -> tuple[int, ...]:
    """The numbers of a cursor of this order; a ValueError for any other text."""
    text = cursor.strip()
    if not _CURSOR.fullmatch(text):
        raise ValueError(
            f'Cursor "{cursor}" cannot be read: it is not a cursor from the last line of a '
            f"find_tasks answer. {_RESTART}"
        )
    numbers = tuple(map(int, text.split("-")))
    if len(numbers) != (3 if completed else 4):  # a place of the completed order is two numbers
        raise ValueError(
            f'Cursor "{cursor}" comes from another order: view "completed" has its own order, '
            f"and a cursor only works in the order it was made in. {_RESTART}"
        )
    return numbers
