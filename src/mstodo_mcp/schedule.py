"""The due date and the repetition of a task: what a write sends for the two.

Real Graph accepts several requests for them and then holds another due date than the one
asked for: a recurrence without its due date or without the zone of that date, and a new due
date for a task that repeats. So a recurrence is written in one shape only, together with its
due date, and a change is sent in a way that was seen to work on the task as it was read.
"""

from dataclasses import dataclass
from datetime import date
from zoneinfo import ZoneInfo

from mstodo_mcp.bodies import absent
from mstodo_mcp.dates import encode_date, parse_date
from mstodo_mcp.items import NewTask, TaskUpdate
from mstodo_mcp.model import Task
from mstodo_mcp.repeat import Repeat, carried, first_due, parse_repeat, pattern, rule_of

CLEAR = {"dueDateTime": None}  # takes the due date away and, from a task that repeats, the rule
NEEDS_DUE = 'A repeating task needs a due date; repeat: "none" in the same item clears both.'
NO_DATE = "A repeating task needs a due date: give due a date or leave it out."
STATUS_APART = (
    "status is not changed in the same item as the repetition of a task, or as the due date of "
    "a task that repeats: send this item without status first, then change the status in a call "
    "of its own (complete_tasks, or update_tasks with status alone)."
)
COMPLETED = (
    "This task is completed, and this server changes neither the repetition of a completed "
    "task nor the due date of one that repeats: reopen it in a call of its own (complete_tasks "
    "with reopen), then send this item again."
)
NOT_REWRITTEN = (
    "This server cannot rewrite the repetition of this task, which a new due date needs: it "
    "ends, or follows a pattern such as the first Monday of every month. Give repeat together "
    "with due to replace the repetition, or change the due date in the To Do app."
)


@dataclass(frozen=True)
class Wanted:
    """What a write is to leave a task with, and what it sends for that."""

    due: date | None
    rule: Repeat | None  # how it repeats; None also for a rule of another kind that stays
    fields: dict  # what the last request carries for the two: nothing where they are so already
    clear: bool = False  # whether a request of its own, CLEAR, takes both away before that
    moved: bool = False  # whether due is the first day of the rule and not the date given or held


def new(item: NewTask, zone: ZoneInfo, today: date) -> Wanted:
    """The due date and the repetition of a task to create; ValueError if one is stated wrongly."""
    given, rule = _stated(item, zone, today)
    due = first_due(rule, given or today) if rule else given  # a repeating task needs a due date
    return Wanted(due, rule, written(due, rule, zone), moved=bool(given) and due != given)


def change(item: TaskUpdate, zone: ZoneInfo, today: date, old: Task | None = None) -> Wanted | None:
    """What ``item`` asks for the two on ``old``, the task as read; None if it gives neither.

    ValueError if that cannot work. Without ``old`` the item is checked as far as it shows that
    by itself, and None is returned.
    """
    if item.due is None and item.repeat is None:
        return None
    given, rule = _stated(item, zone, today)
    if rule and item.due is not None and not given:
        raise ValueError(NO_DATE)
    repeats = bool(old and old.recurrence)
    if (rule or repeats) and item.status is not None:  # never tried on real Graph
        raise ValueError(STATUS_APART)
    if not old:
        return None
    if (rule or repeats) and old.status == "completed":  # never tried either
        raise ValueError(COMPLETED)
    start = given if item.due is not None else old.due
    own = rule_of(old.recurrence) if repeats else None
    if repeats and item.repeat is None:  # only the date changes: the task keeps its rule
        if not given:
            raise ValueError(NEEDS_DUE)  # Graph would take the recurrence away as well, silently
        if given == old.due:
            return Wanted(given, own, {})
        if not own:
            raise ValueError(NOT_REWRITTEN)
        rule = carried(own)
    due = first_due(rule, start or today) if rule else start
    moved = bool(rule and start and due != start)
    if rule:
        # The same rule is one that would be written the same: then nothing is sent for it.
        if due == old.due and own and pattern(rule, due) == pattern(own, due):
            return Wanted(due, rule, {}, moved=moved)
        # A rule is written with its due date, and only onto a task that neither repeats nor is
        # due on another day: Graph kept the old date, or one of its own, in every other try.
        clear = repeats or old.due not in (None, due)
        return Wanted(due, rule, written(due, rule, zone), clear, moved)
    if not repeats:
        return Wanted(due, None, {} if due == old.due else written(due, None, zone) or CLEAR)
    if due == old.due:
        return Wanted(due, None, {"recurrence": None})  # the due date stays
    # Without a date, CLEAR is all there is to send; a new date is taken as asked only after it.
    return Wanted(due, None, written(due, None, zone) or CLEAR, clear=bool(due))


def written(due: date | None, rule: Repeat | None, zone: ZoneInfo) -> dict:
    """The fields that make a task due on ``due`` and repeat by ``rule``, which needs ``due``.

    The range of a recurrence starts on the due date and names the zone in the very words of
    that date: without the zone Graph takes the start as midnight UTC and moves the due date.
    """
    if not due:
        return {}
    when = encode_date(due, zone)
    if not rule:
        return {"dueDateTime": when}
    span = {"type": "noEnd", "startDate": due.isoformat(), "recurrenceTimeZone": when["timeZone"]}
    return {"dueDateTime": when, "recurrence": {"pattern": pattern(rule, due), "range": span}}


def _stated(
    item: NewTask | TaskUpdate, zone: ZoneInfo, today: date
) -> tuple[date | None, Repeat | None]:
    """The date and the rule that ``item`` states; None for one left out or given as none."""
    due = None if absent(item.due) else parse_date(item.due, zone, today=today)
    return due, None if absent(item.repeat) else parse_repeat(item.repeat)
