"""How the live probe report shows things: compact JSON, placeholders for ids, privacy scrub."""

import json
import platform
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl
from zoneinfo import ZoneInfo

import httpx

GRAPH = "https://graph.microsoft.com/v1.0"
LISTS = "/me/todo/lists"
MAX_TEXT = 2000  # longer strings are cut in the report

# The path segment in front of an id decides the placeholder that replaces it.
_PLACEHOLDERS = {
    "lists": "{list}",
    "tasks": "{task}",
    "checklistItems": "{step}",
    "linkedResources": "{link}",
    "attachments": "{attachment}",
}
_USER = re.compile(r"users\('[^']*'\)")
_EMAIL = re.compile(r"[\w.+-]+(?:@|%40)(?!odata\.|microsoft\.graph)[\w-]+(?:\.[\w-]+)+")
_LONG = re.compile(r"(?:[A-Za-z0-9_+=-]|%[0-9A-Fa-f]{2}){40,}")


def short_id(value: str) -> str:
    """An id as the report shows it: its first 8 characters and its length."""
    return f"{value[:8]}…({len(value)})"


def scrub(text: str) -> str:
    """Remove what the automatic report must never contain: account names and whole ids."""
    text = _USER.sub("users('<user>')", text)
    text = _EMAIL.sub("<email>", text)
    return _LONG.sub(lambda match: short_id(match.group()), text)


def yes(value: object) -> str:
    return "yes" if value else "no"


def clip(value: Any) -> Any:
    """A copy of JSON data with ids shortened and very long strings cut."""
    if isinstance(value, dict):
        return {
            key: short_id(item) if key == "id" and isinstance(item, str) else clip(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [clip(item) for item in value]
    if isinstance(value, str) and len(value) > MAX_TEXT:
        return f"{value[:40]}…({len(value)} characters)"
    return value


def compact(value: Any) -> str:
    """JSON on one line, as it appears in the automatic report."""
    return json.dumps(clip(value), ensure_ascii=False, separators=(",", ":"))


def pretty(value: Any) -> str:
    """Complete, indented JSON for --inspect."""
    return json.dumps(value, ensure_ascii=False, indent=2)


def place(path: str, aliases: dict[str, str]) -> str:
    """A path or URL with every id replaced by a placeholder such as {list} or {task}."""
    shown, previous = [], ""
    for segment in path.split("/"):
        if segment in aliases:
            shown.append(aliases[segment])
        elif previous in _PLACEHOLDERS and segment != "delta":
            shown.append(_PLACEHOLDERS[previous])
        else:
            shown.append(segment)
        previous = segment
    return "/".join(shown)


def address(url: str, params: dict[str, str] | None, aliases: dict[str, str]) -> str:
    """A request address for the report: ids as placeholders, the query string decoded."""
    path, _, query = url.partition("?")
    pairs = [*parse_qsl(query, keep_blank_values=True), *(params or {}).items()]
    query = "&".join(f"{name}={value}" for name, value in pairs)
    return place(path, aliases) + (f"?{query}" if query else "")


def header(now: datetime, zone: ZoneInfo, windows: str) -> list[str]:
    """The first lines of the report: when and where the probe ran, and with what."""
    local = now.astimezone(zone)
    return [
        "mstodo-mcp live probe report",
        f"Local time: {local:%Y-%m-%d %H:%M:%S} (UTC{local:%z})",
        f"UTC time:   {now.astimezone(UTC):%Y-%m-%d %H:%M:%S}",
        f"Time zone:  {zone.key} (IANA name), {windows} (Windows name)",
        f"Versions:   Python {platform.python_version()}, httpx {httpx.__version__}",
        "Ids are shown as their first 8 characters and their length. Query strings are shown",
        "decoded; httpx sends them percent-encoded ($ as %24, a space as +, ' as %27, / as %2F).",
    ]


@dataclass
class Reply:
    """One HTTP answer: the status, the headers and the JSON body if there was one."""

    status: int
    headers: httpx.Headers
    data: Any  # the parsed JSON body; None when it is empty or not JSON
    text: str  # the start of the raw body, for errors that are not JSON

    @classmethod
    def of(cls, response: httpx.Response) -> "Reply":
        try:
            data = response.json() if response.content else None
        except ValueError:
            data = None
        return cls(response.status_code, response.headers, data, response.text[:300])

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def get(self, key: str) -> Any:
        """A property of the JSON object in the body; None when there is no such thing."""
        return self.data.get(key) if isinstance(self.data, dict) else None

    @property
    def id(self) -> str | None:
        """The id of what a successful request created or returned."""
        value = self.get("id")
        return value if self.ok and isinstance(value, str) and value else None

    @property
    def items(self) -> list[dict]:
        """The objects of a collection response."""
        value = self.get("value")
        return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []

    @property
    def outcome(self) -> str:
        """The status, followed by Graph's error code when the request failed."""
        if self.ok:
            return str(self.status)
        error = self.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        return f"{self.status} {code or '(no error code)'}"

    @property
    def message(self) -> str:
        """Graph's error message of a failed request; without one, the start of the body."""
        error = self.get("error")
        return str(error.get("message")) if isinstance(error, dict) else self.text

    def then(self, text: str, *, why: bool = False) -> str:
        """``text`` when the request succeeded, otherwise how it was rejected.

        ``why`` adds Graph's error message to the rejection.
        """
        if self.ok:
            return text
        return f"rejected ({self.outcome}{f': {self.message}' if why else ''})"

    def line(
        self,
        show: tuple[str, ...] = (),
        *,
        dump: bool = False,
        listing: bool = False,
        headers: tuple[str, ...] = (),
    ) -> str:
        """The reply as one report line: the status and the part of the body that matters."""
        parts = [f"  -> {self.status}"]
        if not self.ok:
            parts[0] = f"  -> {self.outcome}: {self.message}"
        elif listing:
            link = "present" if self.get("@odata.nextLink") else "absent"
            parts.append(f"{len(self.items)} item(s), nextLink: {link}")
        elif dump:
            parts.append(compact(self.data))
        elif show and not isinstance(self.data, dict):
            parts.append("(no JSON object in the response)")
        elif show:
            parts.append(compact({key: self.data[key] for key in show if key in self.data}))
            absent = [key for key in show if key not in self.data]
            if absent:
                parts.append(f"(absent: {', '.join(absent)})")
        parts += [f"[{name}: {self.headers.get(name, 'absent')}]" for name in headers]
        return " ".join(parts)
