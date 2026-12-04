"""The request bodies of the writes: pure functions from an item to what Graph is sent.

Every body a write sends is built here, but for the due date and the repetition of a task,
which schedule builds: so a shape that real Graph takes differently is corrected in one place.
"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from mstodo_mcp.dates import encode_datetime, parse_local_datetime
from mstodo_mcp.items import NewTask, TaskUpdate
from mstodo_mcp.model import Task

APP = "mstodo-mcp"  # the application a link is said to come from
MAX_TITLE = 255  # what Graph keeps of a title: the rest is cut off
STATUSES = {
    "not started": "notStarted",
    "in progress": "inProgress",
    "waiting on others": "waitingOnOthers",
    "deferred": "deferred",
    "completed": "completed",
}


def new_task(item: NewTask, zone: ZoneInfo, today: date) -> dict:
    """The body that creates ``item``, holding only what it gives; ValueError if it cannot work.

    Its due date and repetition are not in it: schedule.new has them.
    """
    body: dict = {"title": _title(item.title)}
    if item.note:
        body["body"] = _text(item.note)
    if not absent(item.reminder):
        body |= _reminder(item.reminder, zone, today)
    if item.importance:
        body["importance"] = item.importance
    if item.categories:
        body["categories"] = item.categories
    if item.links:
        body["linkedResources"] = [
            {"webUrl": link.url, "displayName": link.name or link.url, "applicationName": APP}
            for link in item.links
        ]
    return body


def new_steps(item: NewTask) -> list[dict]:
    """The bodies that create the steps of ``item``, in order: a request each.

    Graph takes steps with the task as well, but the order they then come back in is not
    verified yet.
    """
    names = [name.strip() for name in item.steps or ()]
    if "" in names:
        raise ValueError(f"Step {names.index('') + 1} is blank.")
    return [{"displayName": name} for name in names]


def task_patch(
    update: TaskUpdate, zone: ZoneInfo, today: date, current: Task | None = None
) -> dict:
    """The properties that ``update`` changes; ValueError if it cannot work.

    The due date and the repetition are not among them: schedule.change has those, and where
    they alone are given the patch is empty. ``current`` is the task as it is now, whose note
    append_note adds to; without it such an update is checked, but its patch is not the one
    to send.
    """
    if update.note is not None and update.append_note is not None:
        raise ValueError("note replaces the note and append_note adds to it: give only one.")
    patch: dict = {}
    if update.title is not None:
        patch["title"] = _title(update.title)
    if update.note is not None:
        patch["body"] = _text(update.note)
    if update.append_note is not None:
        old = current.note if current else ""
        patch["body"] = _text(f"{old}\n{update.append_note}" if old else update.append_note)
    if update.reminder is not None:
        patch |= _reminder(update.reminder, zone, today)
    if update.importance is not None:
        patch["importance"] = update.importance
    if update.categories is not None:
        patch["categories"] = update.categories
    if update.status is not None:
        patch["status"] = STATUSES[update.status]
    if not patch and update.due is None and update.repeat is None:
        raise ValueError("Nothing to change: give at least one field besides task.")
    return patch


def reads_task(update: TaskUpdate) -> bool:
    """Whether the task must be read before ``update`` is sent.

    That is for its note, and for the due date and the repetition it has: they decide how new
    ones are sent.
    """
    given = (update.note, update.append_note, update.due, update.repeat)
    return any(value is not None for value in given)


def list_name(name: str) -> dict:
    """The body that names a list, new or old."""
    return {"displayName": name}


def _title(title: str) -> str:
    """``title`` trimmed; ValueError if it is blank or longer than To Do keeps."""
    title = title.strip()
    if not title:
        raise ValueError("The title is blank.")
    # Graph cuts a longer title without a word. Whether it counts characters or UTF-16 units is
    # not known, so the stricter of the two is applied: units.
    length = len(title.encode("utf-16-le")) // 2
    if length > MAX_TITLE:
        raise ValueError(
            f"The title is {length} characters long, and To Do keeps only the first {MAX_TITLE} "
            "(most emoji count as 2). Shorten it and put the rest in note."
        )
    return title


def _text(note: str) -> dict:
    return {"content": note, "contentType": "text"}


def _reminder(text: str, zone: ZoneInfo, today: date) -> dict:
    if absent(text):
        return {"isReminderOn": False, "reminderDateTime": None}
    return reminder_at(parse_local_datetime(text, zone, today=today), zone)


def reminder_at(moment: datetime, zone: ZoneInfo) -> dict:
    """The fields of a reminder at ``moment``: the one form real Graph was seen to take as asked."""
    return {"reminderDateTime": encode_datetime(moment, zone), "isReminderOn": True}


def absent(text: str | None) -> bool:
    """Whether ``text`` is left out or is the word none: both mean that there is no value."""
    return text is None or text.strip().lower() == "none"
