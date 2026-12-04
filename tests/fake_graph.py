"""In-memory fake of the Microsoft Graph To Do API, served through ``httpx.MockTransport``.

Strict on purpose: query options, properties and routes that our code must not rely on are
rejected, so tests catch misuse instead of passing against a lenient fake.

A repeating task is answered as real Graph was seen to answer, wrong due dates included: see
``fake_recurrence``. Requests about one that real Graph was never sent get 501.
"""

import base64
import copy
import hashlib
import itertools
import json
import re
from collections import deque
from datetime import UTC, date, datetime, time, tzinfo
from http import HTTPStatus
from typing import NamedTuple
from zoneinfo import ZoneInfo, available_timezones

import anyio
import httpx
from fake_recurrence import DAYS, PATTERN, RANGE_KEYS, advance, first, stored
from tzlocal.windows_tz import win_tz

ROOT = ["v1.0", "me", "todo", "lists"]
DELTA_PAGE_SIZE = 5
ID_PREFIX = base64.urlsafe_b64encode(b"\x00\x03$\x00" + b"fake-mailbox".ljust(77, b"\x00")).decode()
CHILDREN = ("checklistItems", "linkedResources", "attachments")
WRITABLE_CHILDREN = CHILDREN[:2]
WELLKNOWN = ("none", "defaultList", "flaggedEmails")
IMPORTANCE = ("low", "normal", "high")
STATUSES = ("notStarted", "inProgress", "completed", "waitingOnOthers", "deferred")
PATTERNS = ("daily", "weekly", "absoluteMonthly", "absoluteYearly")
RELATIVE = ("relativeMonthly", "relativeYearly")  # Graph takes them; the fake cannot work them out
FILTERS = {"status eq 'completed'": True, "status ne 'completed'": False}
# The one other filter that is taken, in the one form real Graph was seen to answer correctly.
COMPLETED_SINCE = re.compile(
    r"status eq 'completed' and completedDateTime/dateTime ge '(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)'",
    re.ASCII,
)
# Only the calendar day is kept of these, not the time; the reminder is an instant.
DAY_FIELDS = ("dueDateTime", "startDateTime", "completedDateTime")
DATE_FIELDS = (*DAY_FIELDS, "reminderDateTime")
DATE_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,7})?")
ZONES = available_timezones()  # exact IANA names; ZoneInfo alone is case-insensitive on Windows
Due = tuple[date, str]  # a due date as it was written: the calendar day and the zone's name

# Writable properties and their JSON types. A type that includes None can be cleared with null.
LIST_FIELDS = {"displayName": str}
STEP_FIELDS = {"displayName": str, "isChecked": bool}
LINK_FIELDS = dict.fromkeys(("webUrl", "applicationName", "displayName", "externalId"), str | None)
TASK_FIELDS = {
    "title": str,
    "body": dict,
    "importance": str,
    "status": str,
    "categories": list,
    "isReminderOn": bool,
    "recurrence": dict | None,
    **dict.fromkeys(DATE_FIELDS, dict | None),
}
# What only the POST of a task takes, or takes differently: links and steps come with a new task
# alone, and its completion date has to be a value.
NEW_TASK_FIELDS = {"completedDateTime": dict, "linkedResources": list, "checklistItems": list}
# The one html body real Graph was sent in the POST of a task, and the text it stored of it.
HTML_AS_TEXT = {"<p>para <b>bold</b></p><ul><li>item</li></ul>": "para bold\r\n\r\n  *   item\r\n"}
WRONG_LIST = "Parent folder specified does not contain a Task with given Id"  # real Graph's words


class RequestRecord(NamedTuple):
    method: str
    path: str  # without the /v1.0 prefix
    params: dict[str, str]
    json: dict | None


class Fault(Exception):
    """A Graph error response. The seeding helpers raise it too when given invalid input."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message = status, code, message


def _require(ok: object, message: str) -> None:
    if not ok:
        raise Fault(400, "BadRequest", message)


def _get(store: dict, key: str):
    """Look up a stored object; a miss is Graph's 404."""
    if key not in store:
        raise Fault(404, "ErrorItemNotFound", "The specified object was not found in the store.")
    return store[key]


def _fields(body: object, spec: dict, *, name: str | None = None, creating: bool = False) -> dict:
    """Check a write body against ``spec``; ``name`` must not be blank, nor absent when creating."""
    _require(isinstance(body, dict), "The request body must be a JSON object.")
    for key, value in body.items():
        _require(key in spec, f"Property '{key}' does not exist or is read-only.")
        _require(isinstance(value, spec[key]), f"Property '{key}' has an invalid value.")
    if name and (creating or name in body):
        _require(body.get(name, "").strip(), f"Property '{name}' must not be empty.")
    return body


def _unseen(seen: object, request: str) -> None:
    """Refuse a request that real Graph was never sent: the fake does not know its answer."""
    if not seen:
        raise Fault(
            501, "NotImplemented", f"fake_graph does not know what Graph makes of {request}."
        )


def _remind(task: dict, changes: dict) -> None:
    """Give ``changes`` the reminder switch that Graph makes of a write to the stored ``task``.

    Real Graph kept the switch on exactly while the task had a reminder time, whatever it was
    sent, and ignored a switch written off on its own. A switch that says something else than
    the time the write leaves is refused: real Graph was never sent one.
    """
    said, timed = changes.pop("isReminderOn", None), "reminderDateTime" in changes
    if not said and not timed:
        return  # the reminder is not written, or only switched off: it stays as it is
    on = changes.get("reminderDateTime", task.get("reminderDateTime")) is not None
    _unseen(said is not False or not on, "a reminder switched off and given a time")
    _unseen(said is not True or on, "a reminder switched on without a time")
    changes["isReminderOn"] = on


def _known(zone: object) -> bool:
    """Whether this names a time zone: Windows names map to IANA names, which pass through."""
    return isinstance(zone, str) and win_tz.get(zone, zone) in ZONES


def _zone(name: str) -> ZoneInfo:
    return ZoneInfo(win_tz.get(name, name))


def _local(value: dict) -> tuple[datetime, ZoneInfo]:
    """Parse a written dateTimeTimeZone into its naive local time and its zone."""
    text, zone = value.get("dateTime"), value.get("timeZone")
    well_formed = len(value) == 2 and isinstance(text, str) and isinstance(zone, str)
    _require(well_formed, "A dateTimeTimeZone needs exactly a dateTime and a timeZone string.")
    _require(DATE_TIME.fullmatch(text) and _known(zone), f"Invalid dateTimeTimeZone: {value}.")
    try:
        return datetime.fromisoformat(text), _zone(zone)
    except ValueError:
        raise Fault(400, "BadRequest", f"Invalid dateTime: {text!r}.") from None


def _utc(moment: datetime) -> dict:
    """An aware datetime the way Graph returns it: in UTC with seven fractional digits."""
    return {"dateTime": f"{moment.astimezone(UTC):%Y-%m-%dT%H:%M:%S.%f}0", "timeZone": "UTC"}


def _midnight(day: date, zone: tzinfo = UTC) -> dict:
    return _utc(datetime.combine(day, time.min, zone))


def _check_rule(rule: dict) -> None:
    """Reject a written recurrence that names no days, has no start or is beyond the fake."""
    pattern, span = rule.get("pattern"), rule.get("range")
    kind = pattern.get("type") if isinstance(pattern, dict) else None
    _unseen(kind not in RELATIVE, f"a {kind} recurrence")
    _require(kind in PATTERNS and set(pattern) <= set(PATTERN), "Invalid pattern.")
    interval = pattern.get("interval", 1)
    _require(isinstance(interval, int) and interval >= 1, "Invalid recurrence interval.")
    days, day, month = (pattern.get(key) for key in ("daysOfWeek", "dayOfMonth", "month"))
    if kind == "weekly":
        named = isinstance(days, list) and days and all(name in DAYS for name in days)
    else:
        in_year = kind != "absoluteYearly" or (isinstance(month, int) and 1 <= month <= 12)
        named = kind == "daily" or (in_year and isinstance(day, int) and 1 <= day <= 31)
    _require(named, f"A {kind} pattern has to name its days.")
    try:
        datetime.strptime(span["startDate"], "%Y-%m-%d")
    except (TypeError, KeyError, ValueError):  # the words are real Graph's for a missing one
        raise Fault(400, "invalidRequest", "Invalid request") from None
    _unseen(span.get("type") == "noEnd", "a recurrence that ends")
    known = set(span) <= RANGE_KEYS and _known(span.get("recurrenceTimeZone", "UTC"))
    _require(known, "Invalid recurrence range.")


def _text_body(value: dict, *, creating: bool) -> dict:
    content, kind = value.get("content", ""), value.get("contentType", "text")
    known = set(value) <= {"content", "contentType"} and isinstance(content, str)
    _require(known and kind in ("text", "html"), "Invalid task body.")
    if creating and kind == "html":  # real Graph kept the words and dropped what formatted them
        _unseen(content in HTML_AS_TEXT, "an html body other than the one it was seen to store")
        return {"content": HTML_AS_TEXT[content], "contentType": "text"}
    return {"content": content, "contentType": kind}


def _task_changes(body: object, *, creating: bool) -> tuple[dict, Due | None]:
    """Validate a task write. Return the normalized changes and the due date as it was written."""
    spec = TASK_FIELDS | NEW_TASK_FIELDS if creating else TASK_FIELDS
    changes = dict(_fields(body, spec, name="title", creating=creating))
    if not creating:  # ignored as on real Graph, null included: a completion keeps its own date
        changes.pop("completedDateTime", None)
    _require(changes.get("importance", "normal") in IMPORTANCE, "Unknown importance.")
    _require(changes.get("status", "notStarted") in STATUSES, "Unknown status.")
    _require(all(isinstance(c, str) for c in changes.get("categories", [])), "Invalid categories.")
    if "body" in changes:
        changes["body"] = _text_body(changes["body"], creating=creating)
    if changes.get("recurrence") is not None:
        _check_rule(changes["recurrence"])
    due = None
    for field in DATE_FIELDS:
        if changes.get(field) is not None:
            local, zone = _local(changes[field])
            if field == "dueDateTime":
                due = (local.date(), changes[field]["timeZone"])
            if field in DAY_FIELDS:  # midnight of that date in the zone it was written in
                changes[field] = _midnight(local.date(), zone)
            else:  # a real instant
                changes[field] = _utc(local.replace(tzinfo=zone))
    return changes, due


def _public(task: dict) -> dict:
    """A task as the API returns it: without the child collections stored alongside it."""
    return {key: value for key, value in task.items() if key not in CHILDREN}


class FakeGraph:
    """Graph To Do kept in dicts. Give ``transport`` and ``get_token`` to the client under test."""

    def __init__(self, *, now: datetime | None = None) -> None:
        self.now = now or datetime.now(UTC)  # the service clock (UTC); assign to move time
        self.page_size = 10  # tasks per page when a request has no $top
        self.max_top = 100  # a larger $top is paged at this size
        self.partial_lists: int | None = None  # GET /lists returns only this many, no nextLink
        self.requests: list[RequestRecord] = []
        self.peak_in_flight = 0  # the most requests ever handled at the same moment
        self.transport = httpx.MockTransport(self._handle)
        self._lists: dict[str, dict] = {}
        self._tasks: dict[str, dict[str, dict]] = {}  # list id -> task id -> task
        self._due: dict[str, Due] = {}  # by task id; keeps recurrences on the same local day
        self._serial = itertools.count(1)
        self._failures: deque[tuple[Fault, dict]] = deque()
        self._in_flight = 0
        self._valid_tokens: set[str] = set()
        self.get_token(True)

    # --- auth and failure injection ---

    def get_token(self, force_refresh: bool = False) -> str:
        """The cached access token, which may have expired; a forced refresh mints a valid one."""
        if force_refresh:
            self._token = f"fake-token-{next(self._serial)}"
            self._valid_tokens.add(self._token)
        return self._token

    def expire_token(self) -> None:
        """Invalidate every token issued so far; requests get 401 until a forced refresh."""
        self._valid_tokens.clear()

    def fail_next(self, status: int, *, retry_after: int | None = None, times: int = 1) -> None:
        """Answer the next ``times`` requests with ``status`` before auth or routing happens."""
        fault = Fault(status, HTTPStatus(status).phrase.replace(" ", ""), "Injected failure.")
        headers = {} if retry_after is None else {"Retry-After": str(retry_after)}
        self._failures.extend([(fault, headers)] * times)

    # --- seeding and inspection ---

    def add_list(
        self, name: str, *, wellknown: str = "none", shared: bool = False, owner: bool = True
    ) -> str:
        _require(wellknown in WELLKNOWN, f"Unknown wellknownListName: {wellknown!r}.")
        list_id = self._id()
        flags = {"isOwner": owner, "isShared": shared, "wellknownListName": wellknown}
        self._lists[list_id] = {"id": list_id, "displayName": name, **flags}
        self._tasks[list_id] = {}
        return list_id

    def add_task(self, list_id: str, title: str, **fields) -> str:
        """Create a task exactly as POST would; ``fields`` use Graph's write JSON shape."""
        return self._create_task(list_id, {"title": title, **copy.deepcopy(fields)})["id"]

    def add_step(self, list_id: str, task_id: str, name: str, *, checked: bool = False) -> str:
        body = {"displayName": name, "isChecked": checked}
        return self._add_child(self._task_in(list_id, task_id), "checklistItems", body)["id"]

    def add_link(
        self, list_id: str, task_id: str, *, url: str, name: str = "", app: str = ""
    ) -> str:
        body = {"webUrl": url, "displayName": name, "applicationName": app}
        return self._add_child(self._task_in(list_id, task_id), "linkedResources", body)["id"]

    def add_attachment(
        self,
        list_id: str,
        task_id: str,
        *,
        name: str,
        size: int,
        content_type: str = "application/octet-stream",
    ) -> str:
        """Attach file metadata; Graph serves the content elsewhere and the fake has none."""
        task = self._task_in(list_id, task_id)
        meta = {"name": name, "contentType": content_type, "size": size}
        item = {"id": self._id(), **meta, "lastModifiedDateTime": self._stamp()}
        task["attachments"].append(item)
        task["hasAttachments"] = True
        return item["id"]

    def task(self, task_id: str) -> dict:
        """The stored task, including its checklistItems, linkedResources and attachments lists."""
        for tasks in self._tasks.values():
            if task_id in tasks:
                return tasks[task_id]
        raise KeyError(task_id)

    def tasks_in(self, list_id: str) -> list[dict]:
        return list(self._tasks[list_id].values())

    def list_named(self, name: str) -> dict | None:
        return next((item for item in self._lists.values() if item["displayName"] == name), None)

    # --- HTTP plumbing ---

    def _id(self) -> str:
        """A 120-character id shaped like Graph's: long shared prefix, short distinct middle."""
        digest = hashlib.sha256(str(next(self._serial)).encode()).digest()
        return ID_PREFIX + base64.urlsafe_b64encode(digest[:6]).decode() + "AAA="

    def _stamp(self) -> str:
        return f"{self.now:%Y-%m-%dT%H:%M:%S.%f}0Z"

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        path = request.url.path.removeprefix("/v1.0")
        self.requests.append(RequestRecord(request.method, path, dict(request.url.params), body))
        self._in_flight += 1
        self.peak_in_flight = max(self.peak_in_flight, self._in_flight)
        try:
            # Yield once, so that overlapping requests really are in flight at the same time.
            await anyio.sleep(0)
            return self._respond(request, body)
        finally:
            self._in_flight -= 1

    def _respond(self, request: httpx.Request, body: object) -> httpx.Response:
        headers = None
        try:
            if self._failures:
                fault, headers = self._failures.popleft()
                raise fault
            scheme, _, token = request.headers.get("Authorization", "").partition(" ")
            if scheme != "Bearer" or token not in self._valid_tokens:
                raise Fault(401, "InvalidAuthenticationToken", "Token missing or expired.")
            result = self._route(request.method, request.url, body)
        except Fault as fault:
            error = {"code": fault.code, "message": fault.message}
            return httpx.Response(fault.status, headers=headers, json={"error": error})
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(201 if request.method == "POST" else 200, json=result)

    def _route(self, method: str, url: httpx.URL, body: object) -> object:
        segments = url.path.strip("/").split("/")
        no_route = Fault(501, "NotImplemented", f"fake_graph has no route for {method} {url.path}.")
        if segments[:4] != ROOT:
            raise no_route
        rest, params, allowed = segments[4:], dict(url.params), set()
        if method == "GET" and rest[1:] == ["tasks"]:
            allowed = {"$top", "$skip", "$filter"}
        elif method == "GET" and rest == ["delta"]:
            allowed = {"$skiptoken"}
        unsupported = sorted(params.keys() - allowed)
        _require(not unsupported, f"Query options {unsupported} are not supported on this request.")

        match method, rest:
            case "GET", []:
                return {"value": list(self._lists.values())[: self.partial_lists]}
            case "POST", []:
                name = _fields(body, LIST_FIELDS, name="displayName", creating=True)["displayName"]
                return self._lists[self.add_list(name)]
            case "GET", ["delta"]:
                return self._delta(url, params)
            case "GET", [list_id]:
                return _get(self._lists, list_id)
            case "PATCH", [list_id]:
                target = _get(self._lists, list_id)
                target.update(_fields(body, LIST_FIELDS, name="displayName"))
                return target
            case "DELETE", [list_id]:
                _get(self._lists, list_id)
                del self._lists[list_id], self._tasks[list_id]
            case "GET", [list_id, "tasks"]:
                return self._page(url, params, list(_get(self._tasks, list_id).values()))
            case "POST", [list_id, "tasks"]:
                return self._written(self._create_task(list_id, body))
            case "GET", [list_id, "tasks", task_id]:
                return _public(self._task_in(list_id, task_id))
            case "PATCH", [list_id, "tasks", task_id]:
                task = self._task_in(list_id, task_id)
                self._write_task(list_id, task, body, creating=False)
                return self._written(task)
            case "DELETE", [list_id, "tasks", task_id]:
                self._task_in(list_id, task_id)
                del self._tasks[list_id][task_id]
            case "GET", [list_id, "tasks", task_id, kind] if kind in CHILDREN:
                return {"value": self._task_in(list_id, task_id)[kind]}
            case "POST", [list_id, "tasks", task_id, kind] if kind in WRITABLE_CHILDREN:
                return self._add_child(self._task_in(list_id, task_id), kind, body)
            case "PATCH", [list_id, "tasks", task_id, kind, item_id] if kind in WRITABLE_CHILDREN:
                return self._write_child(kind, self._child(list_id, task_id, kind, item_id), body)
            case "DELETE", [list_id, "tasks", task_id, kind, item_id] if kind in WRITABLE_CHILDREN:
                item = self._child(list_id, task_id, kind, item_id)
                self._task_in(list_id, task_id)[kind].remove(item)
            case _:
                raise no_route

    def _delta(self, url: httpx.URL, params: dict) -> dict:
        token = params.get("$skiptoken", "0")
        _require(token.isdecimal(), "Invalid $skiptoken.")
        lists, end = list(self._lists.values()), int(token) + DELTA_PAGE_SIZE
        page = {"value": lists[end - DELTA_PAGE_SIZE : end]}
        if end < len(lists):
            page["@odata.nextLink"] = str(url.copy_with(params={"$skiptoken": end}))
        else:
            page["@odata.deltaLink"] = str(url.copy_with(params={"$deltatoken": "fake"}))
        return page

    def _page(self, url: httpx.URL, params: dict, tasks: list[dict]) -> dict:
        if "$filter" in params:
            clause = params["$filter"]
            since = COMPLETED_SINCE.fullmatch(clause)
            _require(since or clause in FILTERS, "Only status and completion date can be filtered.")
            completed = bool(since) or FILTERS[clause]
            tasks = [task for task in tasks if (task["status"] == "completed") is completed]
            if since:  # the stored UTC value against the one given, as text: each has one form
                tasks = [
                    task for task in tasks if task["completedDateTime"]["dateTime"] >= since[1]
                ]
        top, skip = params.get("$top", str(self.page_size)), params.get("$skip", "0")
        _require(top.isdecimal() and int(top) >= 1 and skip.isdecimal(), "Invalid $top or $skip.")
        start, size = int(skip), min(int(top), self.max_top)
        page = {"value": [_public(task) for task in tasks[start : start + size]]}
        if start + size < len(tasks):
            page["@odata.nextLink"] = str(url.copy_merge_params({"$skip": start + size}))
        return page

    # --- tasks and their children ---

    def _task_in(self, list_id: str, task_id: str) -> dict:
        tasks = _get(self._tasks, list_id)
        if task_id not in tasks and any(task_id in other for other in self._tasks.values()):
            raise Fault(400, "invalidRequest", WRONG_LIST)  # a task that is nowhere is a 404
        return _get(tasks, task_id)

    def _create_task(self, list_id: str, body: object) -> dict:
        tasks = _get(self._tasks, list_id)
        task = {
            "id": self._id(),
            "body": {"content": "", "contentType": "text"},
            "importance": "normal",
            "status": "notStarted",
            "categories": [],
            "isReminderOn": False,
            "hasAttachments": False,
            "createdDateTime": self._stamp(),
            **{kind: [] for kind in CHILDREN},
        }
        self._write_task(list_id, task, body, creating=True)
        tasks[task["id"]] = task
        return task

    def _write_task(self, list_id: str, task: dict, body: object, *, creating: bool) -> None:
        """Apply a task write to the stored ``task``; a rejected write changes nothing."""
        changes, due = _task_changes(body, creating=creating)
        for kind in WRITABLE_CHILDREN:  # links and steps: only accepted for a task not stored yet
            for item in changes.pop(kind, []):
                self._add_child(task, kind, item)
        due = self._repeat(task, changes, due) or self._due.get(task["id"])
        _remind(task, changes)
        draft = {key: value for key, value in (task | changes).items() if value is not None}
        recurs, completed = "recurrence" in draft, draft["status"] == "completed"
        _unseen(
            not (creating and recurs and completed), "a completed task created with a recurrence"
        )
        _require(
            completed or "completedDateTime" not in changes,
            "Only a completed task can have a completedDateTime.",
        )
        draft["lastModifiedDateTime"] = self._stamp()
        if not completed:
            draft.pop("completedDateTime", None)
        elif task["status"] != "completed":
            draft.setdefault("completedDateTime", _midnight(self.now.date()))  # unless written
            if recurs and not creating:
                due = self._roll_over(list_id, draft, due)
        task.clear()
        task.update(draft)
        if due:
            self._due[task["id"]] = due

    def _repeat(self, task: dict, changes: dict, due: Due | None) -> Due | None:
        """Give ``changes`` the due date and the recurrence that Graph makes of a write.

        ``due`` is the due date the request wrote. What the task is due on from now on is
        returned; None when the write leaves that as it is, or takes the due date away.
        """
        rule, repeats = changes.get("recurrence"), "recurrence" in task
        clears = "dueDateTime" in changes and not due
        if "recurrence" in changes and rule is None:
            _unseen(repeats, "recurrence null where nothing repeats")
            _unseen(not due, "a new due date with recurrence null")
        if rule:  # the range decides the day; of the due date only the zone counts
            _unseen(not clears, "a recurrence with dueDateTime null")
            name, span = due[1] if due else "UTC", rule["range"]
            start = date.fromisoformat(span["startDate"])
            if repeats and due:
                # Seen once (D+3 and a daily rule from D+3 onto a daily task due D, which came
                # back due D+1): the range as sent, the task a period after its old due date.
                day = advance(self._due[task["id"]][0], task["recurrence"]["pattern"])
            else:
                since = _zone(span.get("recurrenceTimeZone", "UTC"))
                day = start = first(PATTERN | rule["pattern"], start, since, _zone(name))
            changes["recurrence"] = stored(rule["pattern"], start)
            changes["dueDateTime"] = _midnight(day, _zone(name))
            return day, name
        if repeats and due:  # a new due date alone does not move it: due on its start, in UTC
            day = date.fromisoformat(task["recurrence"]["range"]["startDate"])
            changes["dueDateTime"] = _midnight(day)
            return day, "UTC"
        if clears:
            changes["recurrence"] = None  # losing its due date ends a recurrence
        return due

    def _roll_over(self, list_id: str, draft: dict, due: Due) -> Due:
        """Leave a completed copy of a recurring task and reopen ``draft`` one period later.

        The copy keeps the recurrence, and is stamped with midnight of the day it was done in
        the zone of its due date; the open task keeps the form of its due date and its start.
        """
        day, name = due
        zone = _zone(name)
        later = advance(day, draft["recurrence"]["pattern"])
        done = copy.deepcopy(draft) | {"id": self._id(), "createdDateTime": self._stamp()}
        done["completedDateTime"] = _midnight(self.now.astimezone(zone).date(), zone)
        self._tasks[list_id][done["id"]] = done
        self._due[done["id"]] = due
        draft |= {"status": "notStarted", "dueDateTime": _midnight(later, zone)}
        del draft["completedDateTime"]
        return later, name

    def _written(self, task: dict) -> dict:
        """A task as the answer to a write shows it.

        A repeating task comes back due at midnight in the zone its due date was written in,
        the range naming that zone; a GET shows the same instant in UTC, and UTC in the range.
        """
        shown = copy.deepcopy(_public(task))
        if "recurrence" in shown:
            day, name = self._due[task["id"]]
            shown["dueDateTime"] = {"dateTime": f"{day}T00:00:00.0000000", "timeZone": name}
            shown["recurrence"]["range"]["recurrenceTimeZone"] = name
        return shown

    def _child(self, list_id: str, task_id: str, kind: str, item_id: str) -> dict:
        return _get({item["id"]: item for item in self._task_in(list_id, task_id)[kind]}, item_id)

    def _add_child(self, task: dict, kind: str, body: object) -> dict:
        if kind == "linkedResources":
            blank = dict.fromkeys(LINK_FIELDS)
        else:
            blank = {"isChecked": False, "createdDateTime": self._stamp()}
        task[kind].append(self._write_child(kind, {"id": self._id(), **blank}, body, creating=True))
        return task[kind][-1]

    def _write_child(self, kind: str, item: dict, body: object, *, creating: bool = False) -> dict:
        if kind == "linkedResources":
            item.update(_fields(body, LINK_FIELDS))
            return item
        was_checked = item["isChecked"]
        item.update(_fields(body, STEP_FIELDS, name="displayName", creating=creating))
        if not item["isChecked"]:
            item.pop("checkedDateTime", None)
        elif not was_checked:
            item["checkedDateTime"] = self._stamp()
        return item
