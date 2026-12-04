"""Lists, tasks and task details as the tools see them, decoded from Graph JSON."""

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from html.parser import HTMLParser
from typing import Self
from zoneinfo import ZoneInfo

from mstodo_mcp.dates import decode_completed, decode_date, decode_datetime


@dataclass(frozen=True)
class TaskList:
    id: str
    name: str
    wellknown: str  # none, defaultList or flaggedEmails
    is_shared: bool
    is_owner: bool

    @classmethod
    def from_graph(cls, raw: dict) -> Self:
        return cls(
            id=raw["id"],
            name=raw.get("displayName") or "",
            wellknown=raw.get("wellknownListName") or "none",
            is_shared=raw.get("isShared", False),
            is_owner=raw.get("isOwner", True),
        )


@dataclass(frozen=True)
class Task:
    """A task with its dates and times in the user's zone."""

    id: str
    list_id: str
    list_name: str
    title: str
    status: str  # notStarted, inProgress, completed, waitingOnOthers or deferred
    importance: str  # low, normal or high
    due: date | None
    completed: date | None
    reminder: datetime | None  # None unless the reminder is switched on
    recurrence: dict | None  # as Graph returns it: the pattern and the range
    note: str  # the body as plain text
    categories: tuple[str, ...]
    has_attachments: bool
    created: datetime
    modified: datetime

    @classmethod
    def from_graph(cls, raw: dict, task_list: TaskList, zone: ZoneInfo) -> Self:
        reminder = raw.get("reminderDateTime") if raw.get("isReminderOn") else None
        modified = datetime.fromisoformat(raw["lastModifiedDateTime"]).astimezone(zone)
        return cls(
            id=raw["id"],
            list_id=task_list.id,
            list_name=task_list.name,
            title=raw.get("title") or "",
            status=raw.get("status") or "notStarted",
            importance=raw.get("importance") or "normal",
            due=decode_date(raw.get("dueDateTime"), zone),
            completed=decode_completed(raw.get("completedDateTime"), modified, zone),
            reminder=decode_datetime(reminder, zone),
            recurrence=raw.get("recurrence"),
            note=_note(raw.get("body") or {}),
            categories=tuple(raw.get("categories") or ()),
            has_attachments=raw.get("hasAttachments", False),
            created=datetime.fromisoformat(raw["createdDateTime"]).astimezone(zone),
            modified=modified,
        )


@dataclass(frozen=True)
class Step:
    id: str
    name: str
    checked: bool

    @classmethod
    def from_graph(cls, raw: dict) -> Self:
        return cls(raw["id"], raw.get("displayName") or "", raw.get("isChecked", False))


@dataclass(frozen=True)
class Link:
    name: str  # may be empty
    url: str

    @classmethod
    def from_graph(cls, raw: dict) -> Self:
        name = raw.get("displayName") or raw.get("applicationName") or ""
        return cls(name, raw.get("webUrl") or "")


@dataclass(frozen=True)
class Attachment:
    name: str
    content_type: str
    size: int  # bytes

    @classmethod
    def from_graph(cls, raw: dict) -> Self:
        return cls(raw.get("name") or "", raw.get("contentType") or "", raw.get("size") or 0)


@dataclass(frozen=True)
class TaskDetails:
    """A task with everything that hangs on it, under the handle it is shown by."""

    handle: str
    task: Task
    steps: tuple[Step, ...]  # in the order they are numbered for the user
    links: tuple[Link, ...]
    attachments: tuple[Attachment, ...]


def numbered_steps(raw: Iterable[dict]) -> tuple[Step, ...]:
    """Steps in the order their numbers follow, which is the order Graph returns them in.

    Step 1 is the first element. Tools that change steps address them by this number. Graph
    returns steps as they were made, and nothing else tells that order: some time after a step
    was made its creation time loses the fraction of its second.
    """
    return tuple(Step.from_graph(step) for step in raw)


def shared_names(lists: Iterable[TaskList]) -> set[str]:
    """The names, casefolded, that more than one of ``lists`` carries."""
    counts = Counter(item.name.casefold() for item in lists)
    return {name for name, count in counts.items() if count > 1}


def _note(body: dict) -> str:
    content = body.get("content") or ""
    if body.get("contentType") == "html":
        return html_to_text(content)
    return content.replace("\r\n", "\n").replace("\r", "\n").strip()


_HIDDEN = {"script", "style", "title"}
_BLOCKS = {"p", "div", "li", "tr", "ul", "ol", "table", "blockquote", "pre"}
_BLOCKS |= {"h1", "h2", "h3", "h4", "h5", "h6"}
_LINKED = {"http", "https", "mailto"}  # the link targets worth keeping in the text


class _TextOf(HTMLParser):
    """Collects the visible text of a document, with a line break at each block end.

    A link to the web or to a mail address keeps its target: ``text (url)``.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._hidden = 0
        self._link = ("", 0)  # the target of the open link and where its text starts

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in _HIDDEN:
            self._hidden += 1
        elif tag == "br":
            self.parts.append("\n")
        elif tag == "a":
            self._link = ((dict(attrs).get("href") or "").strip(), len(self.parts))

    def handle_endtag(self, tag: str) -> None:
        if tag in _HIDDEN:
            self._hidden = max(self._hidden - 1, 0)
        elif tag in _BLOCKS:
            self.parts.append("\n")
        elif tag == "a":
            (url, start), self._link = self._link, ("", 0)
            if url.partition(":")[0].lower() in _LINKED:
                text = " ".join("".join(self.parts[start:]).split())
                if not text:
                    self.parts.append(url)
                elif text not in (url, url.removeprefix("mailto:")):  # else the text says it all
                    self.parts.append(f" ({url})")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.parts.append(re.sub(r"\s+", " ", data))  # line breaks in the source mean nothing


def html_to_text(html: str) -> str:
    """The text of an html body: tags dropped, entities resolved, blocks on their own lines."""
    parser = _TextOf()
    parser.feed(html)
    parser.close()
    lines = [" ".join(line.split()) for line in "".join(parser.parts).split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
