"""The plain text the three read tools answer with: pure functions over the model."""

from collections.abc import Mapping, Sequence
from datetime import date, datetime

from mstodo_mcp import steps
from mstodo_mcp.model import Task, TaskDetails, TaskList, shared_names

# Spelled out here rather than taken from strftime, whose names follow the machine's locale.
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_GRAPH_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_STATUSES = {
    "notStarted": "not started",
    "inProgress": "in progress",
    "waitingOnOthers": "waiting on others",
    "deferred": "deferred",
    "completed": "completed",
}
_UNITS = {
    "daily": "day",
    "weekly": "week",
    "absoluteMonthly": "month",
    "relativeMonthly": "month",
    "absoluteYearly": "year",
    "relativeYearly": "year",
}


def list_lists(lists: Sequence[TaskList]) -> str:
    """Every list on a line of its own; lists that share a name also show their id."""
    clashing = shared_names(lists)
    lines = [f"{count(len(lists), 'list')}:"]
    for item in lists:
        flags = [
            "default" if item.wellknown == "defaultList" else "",
            "flagged emails" if item.wellknown == "flaggedEmails" else "",
            "shared" if item.is_shared else "",
            "" if item.is_owner else "not owner",
            f"id: {item.id}" if item.name.casefold() in clashing else "",
        ]
        shown = ", ".join(filter(None, flags))
        lines.append(f"{item.name}  ({shown})" if shown else item.name)
    return "\n".join(lines)


def find_tasks(
    tasks: Sequence[Task],
    handles: Sequence[str],
    *,
    filters: Mapping[str, str | int],
    total: int,
    start: int,
    cursor: str | None,
    today: date,
    zone: str,
    show_list: bool,
) -> str:
    """One page of a search: today's date, the count with the filters, then a line per task.

    ``tasks`` are the ``total`` matches from offset ``start`` on, ``handles`` theirs in order;
    ``cursor`` is the one that the page after them takes, when there is such a page.
    """
    echo = ", ".join(
        f'{name} "{value}"' if isinstance(value, str) else f"{name} {value}"
        for name, value in filters.items()
    )
    summary = f"{count(total, 'task') if total else 'No tasks'}, {echo}."
    end = start + len(tasks)
    if len(tasks) < total:
        shown = f"Showing {start + 1}-{end}." if tasks else "No more tasks after this cursor."
        summary += f" {shown}"
    lines = [f"Today is {day(today)} ({zone}).", summary]
    if tasks:
        pairs = zip(handles, tasks, strict=True)
        lines += [
            "",
            *(task_line(handle, task, today, show_list=show_list) for handle, task in pairs),
        ]
    if cursor:
        again = f'call find_tasks again with the same arguments and cursor="{cursor}".'
        lines += ["", f"{total - end} more: {again}"]
    return "\n".join(lines)


def task_line(handle: str, task: Task, today: date, *, show_list: bool = True) -> str:
    """Handle, title, the attributes that apply in parentheses, and the list in brackets."""
    nearness = _nearness(task, today)
    attributes = [
        f"due {day(task.due)}{f', {nearness}' if nearness else ''}" if task.due else "",
        _status(task) if task.status == "completed" else "",
        task.importance if task.importance != "normal" else "",
        _status(task) if task.status not in ("notStarted", "completed") else "",
        "repeats" if task.recurrence else "",
        f"reminder {_minute(task.reminder)}" if task.reminder else "",
        "note" if task.note else "",
        "attachments" if task.has_attachments else "",
        *(f"#{category}" for category in task.categories),
    ]
    parts = [handle, task.title]
    if any(attributes):
        parts.append(f"({'; '.join(filter(None, attributes))})")
    if show_list:
        parts.append(f"[{task.list_name}]")
    return "  ".join(parts)


def get_tasks(results: Sequence[TaskDetails | str], today: date) -> str:
    """A block per task, or the line that says why there is none, a line of dashes between them."""
    blocks = (item if isinstance(item, str) else task_block(item, today) for item in results)
    return "\n\n---\n\n".join(blocks)  # a blank line alone would not do: notes contain them


def task_block(details: TaskDetails, today: date) -> str:
    """Everything about one task; lines without a value are left out, the note comes whole."""
    task = details.task
    nearness = _nearness(task, today)
    lines = [
        f"{details.handle}  {task.title}",
        f"List: {task.list_name}",
        f"Status: {_status(task)}",
        f"Due: {day(task.due)}{f' ({nearness})' if nearness else ''}" if task.due else "",
        f"Reminder: {_minute(task.reminder)}" if task.reminder else "",
        f"Importance: {task.importance}" if task.importance != "normal" else "",
        f"Repeats: {repeats(task.recurrence['pattern'])}" if task.recurrence else "",
        f"Categories: {', '.join(task.categories)}" if task.categories else "",
        f"Created: {_minute(task.created)} · Modified: {_minute(task.modified)}",
        *steps.block(details.steps),  # with the numbers that edit_steps names them by
    ]
    if details.links:
        lines.append("Links:")  # a link that is stored under its url has no name of its own
        named = [("" if link.name == link.url else link.name, link.url) for link in details.links]
        lines += [f"  - {': '.join(filter(None, pair))}" for pair in named]
    if details.attachments:
        lines.append("Attachments:")
        lines += [f"  - {a.name} ({a.content_type}, {_size(a.size)})" for a in details.attachments]
    lines = list(filter(None, lines))
    if task.note:
        lines += ["Note:", task.note]  # last and as it is, blank lines included
    return "\n".join(lines)


def repeats(pattern: dict) -> str:
    """A Graph recurrence pattern in plain words, such as ``every 2 weeks on Mon``."""
    kind = pattern.get("type")
    if kind not in _UNITS:
        return "on a custom schedule"
    interval = pattern.get("interval") or 1
    every = f"every {_UNITS[kind]}" if interval == 1 else f"every {interval} {_UNITS[kind]}s"
    numbers = sorted(_GRAPH_DAYS.index(day) for day in pattern.get("daysOfWeek") or ())
    days = ", ".join(WEEKDAYS[number] for number in numbers)
    month = MONTHS[(pattern.get("month") or 1) - 1]
    match kind:
        case "weekly":
            on = days
        case "absoluteMonthly":
            on = f"day {pattern.get('dayOfMonth')}"
        case "absoluteYearly":
            on = f"{month} {pattern.get('dayOfMonth')}"
        case "relativeMonthly":
            on = f"the {pattern.get('index')} {days}"
        case "relativeYearly":
            on = f"the {pattern.get('index')} {days} of {month}"
        case _:
            on = ""
    return f"{every} on {on}" if on else every


def count(number: int, noun: str) -> str:
    """So many of a thing: ``1 task``, ``3 tasks``."""
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def day(when: date) -> str:
    """A date with its weekday before it: ``Fri 2026-12-04``."""
    return f"{WEEKDAYS[when.weekday()]} {when.isoformat()}"


def _minute(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M")


def _nearness(task: Task, today: date) -> str:
    """How close the due date of an open task is, when that is worth a word."""
    if task.due is None or task.status == "completed":
        return ""
    days = (task.due - today).days
    return f"overdue {-days}d" if days < 0 else {0: "today", 1: "tomorrow"}.get(days, "")


def _status(task: Task) -> str:
    if task.status == "completed" and task.completed:
        return f"completed {task.completed.isoformat()}"
    return _STATUSES.get(task.status, task.status)


def _size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    return f"{round(size / 1024)} KB" if size < 1024**2 else f"{size / 1024**2:.1f} MB"
