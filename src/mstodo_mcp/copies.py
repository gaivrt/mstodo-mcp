"""The copy that a move makes of a task, and what has to be the same in the task and its copy."""

from collections.abc import Sequence
from zoneinfo import ZoneInfo

from mstodo_mcp import render
from mstodo_mcp.bodies import reminder_at
from mstodo_mcp.dates import decode_date, encode_date
from mstodo_mcp.model import Task
from mstodo_mcp.repeat import rule_of
from mstodo_mcp.schedule import written

LINK_KEYS = ("webUrl", "displayName", "applicationName", "externalId")
DEFAULTS = {"importance": "normal", "status": "notStarted", "categories": []}  # of a new task


def new_copy(task: Task, raw: dict, links: Sequence[dict], zone: ZoneInfo) -> dict:
    """The body of the POST that creates a copy of ``task``, read as ``raw`` with its ``links``.

    What Graph returns as data goes back as it came. A day does not: it comes back as an
    instant in UTC, which written back would be another day, so it is written again as that
    day in ``zone``. A reminder is written as create_tasks writes one, and only while it is on:
    Graph was seen to keep the switch on exactly while there is a time, so the time left on a
    reminder that is off is not copied. The due date and the repetition go in the one shape they
    are written in anywhere (schedule.written), which takes a rule that rule_of can rebuild. A
    completed task
    is copied without its repetition, which no longer does anything, and with the day it shows
    as completed, which need not be the date of its stamp.
    """
    body: dict = {"title": task.title}
    note = raw.get("body") or {}
    if note.get("content"):
        body["body"] = {"content": note["content"], "contentType": note.get("contentType", "text")}
    body |= {key: raw[key] for key, usual in DEFAULTS.items() if raw.get(key, usual) != usual}
    if task.reminder:
        body |= reminder_at(task.reminder, zone)
    if start := decode_date(raw.get("startDateTime"), zone):
        body["startDateTime"] = encode_date(start, zone)
    completed = task.status == "completed"
    if completed and task.completed:
        body["completedDateTime"] = encode_date(task.completed, zone)
    rule = rule_of(task.recurrence) if task.recurrence and not completed else None
    body |= written(task.due, rule, zone)
    if links:
        body["linkedResources"] = [
            {key: link[key] for key in LINK_KEYS if link.get(key)} for link in links
        ]
    return body


def new_steps(steps: Sequence[dict]) -> list[dict]:
    """The bodies of the POSTs that give a copy the ``steps`` of its original, in their order."""
    return [
        {"displayName": step.get("displayName") or "", "isChecked": bool(step.get("isChecked"))}
        for step in steps
    ]


def kept(
    task: Task, raw: dict, steps: Sequence[dict], links: Sequence[dict], zone: ZoneInfo
) -> dict:
    """What a move keeps of a task, each part under the name a line gives it, ready to compare.

    A task and its copy are the same for a move when these are equal. What only looks different
    in what Graph returns is the same here: the order of categories and of links, the line ends
    of a plain note, an empty value and none in a link, the form of a date. The repetition that
    a completed task still carries does not count: its copy is made without one. Nor does the
    time left on a reminder that is off.
    """
    repeats = task.recurrence if task.status != "completed" else None
    return {
        "title": task.title,
        "note": (
            task.note,
            (raw.get("body") or {}).get("contentType", "text") if task.note else "",
        ),
        "importance": task.importance,
        "categories": sorted(task.categories),
        "status": task.status,
        "due date": task.due,
        "start date": decode_date(raw.get("startDateTime"), zone),
        "reminder": task.reminder,
        "completion date": task.completed,
        # rule_of leaves the day of the month and the month to the due date: the words name them
        "repetition": repeats and (rule_of(repeats), render.repeats(repeats.get("pattern") or {})),
        "steps": [(step.get("displayName") or "", bool(step.get("isChecked"))) for step in steps],
        "links": sorted(tuple(link.get(key) or "" for key in LINK_KEYS) for link in links),
    }


def differences(original: dict, copy: dict) -> list[str]:
    """The names of the parts in which ``copy`` is not what ``original`` is, both as kept()."""
    return [part for part, value in original.items() if copy[part] != value]
