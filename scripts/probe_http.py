"""The probe's HTTP session: the one write guard, throttle retries, paging, request logging."""

import asyncio
import contextlib
import time
import traceback
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from probe_report import GRAPH, LISTS, Reply, address, compact, place

from mstodo_mcp.dates import graph_zone_name

PREFIX = "mstodo-mcp probe "  # the temp list's name starts with it; --cleanup deletes by it
THROTTLED = (429, 503, 504)
MAX_RETRIES = 3
DEFAULT_WAIT, MAX_WAIT = 5.0, 60.0  # seconds: without a usable Retry-After, and at most
MAX_PAGES = 200


class Refused(Exception):
    """The probe refused to send a request: a write outside its temp list, or a foreign address."""


class Skip(Exception):
    """A step cannot run because a request it depends on did not succeed."""


def need(source: Reply | dict | None) -> str:
    """The id of something an earlier request created or listed; Skip when there is none."""
    value = source.get("id") if isinstance(source, dict) else source.id if source else None
    if not (isinstance(value, str) and value):
        raise Skip("the request this step depends on did not return an id")
    return value


def failure(exc: BaseException) -> str:
    """An exception for the report: its type, its text and where it was raised."""
    frames = traceback.extract_tb(exc.__traceback__)
    where = f" at {Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else ""
    return f"{type(exc).__name__}: {exc}{where}"


def _wait(retry_after: str | None) -> float:
    """Seconds to wait before a retry: Retry-After, 5 without a usable one, never above 60."""
    try:
        seconds = float(retry_after) if retry_after is not None else DEFAULT_WAIT
    except ValueError:
        seconds = DEFAULT_WAIT
    return min(seconds, MAX_WAIT) if seconds >= 0 else DEFAULT_WAIT


def _probe_name(body: Any) -> bool:
    name = body.get("displayName") if isinstance(body, dict) else None
    return isinstance(name, str) and name.startswith(PREFIX)


@dataclass
class Listing:
    """A collection read page by page."""

    replies: list[Reply] = field(default_factory=list)
    links: list[str] = field(default_factory=list)  # every @odata.nextLink that came back
    delta_link: str | None = None
    problem: str = ""  # why reading stopped early, if it did

    @property
    def items(self) -> list[dict]:
        return [item for reply in self.replies if reply.ok for item in reply.items]

    @property
    def statuses(self) -> list[int]:
        return [reply.status for reply in self.replies]


@dataclass
class Session:
    """What one run shares: the HTTP client, the clock, the output sink and what was learned."""

    client: httpx.AsyncClient
    out: Callable[[str], None]
    zone: ZoneInfo = field(default_factory=lambda: ZoneInfo("UTC"))
    now: datetime = field(default_factory=lambda: datetime.now(UTC))  # when the run started
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    read_only: bool = False  # --inspect: every write is refused
    temp_id: str | None = None
    temp_name: str = ""
    deleted: bool = False  # whether the temp list is known to be gone again
    letter: str = ""  # the experiment that is running
    default_list_id: str | None = None  # found by experiment A, used by L
    aliases: dict[str, str] = field(default_factory=dict)  # special ids and their placeholders
    throttled: list[tuple[int, str | None]] = field(default_factory=list)  # status, Retry-After
    conclusions: list[tuple[str, str]] = field(default_factory=list)  # letter, text
    sent: int = 0
    _started: float = field(default_factory=time.monotonic)

    # --- the clock and the addresses the experiments use ---

    @property
    def today(self) -> date:
        """D: the date in the user's zone when the run started."""
        return self.now.astimezone(self.zone).date()

    @property
    def current(self) -> datetime:
        """The time right now, counted on from the clock value the run started with."""
        return self.now + timedelta(seconds=time.monotonic() - self._started)

    @property
    def windows_zone(self) -> str:
        return graph_zone_name(self.zone)

    @property
    def temp_path(self) -> str:
        return f"{LISTS}/{self.temp_id}"

    @property
    def tasks(self) -> str:
        return f"{self.temp_path}/tasks"

    def task(self, source: Reply | dict | None, *more: str) -> str:
        """Path of a task of the temp list, or of something below it; Skip without its id."""
        return "/".join([self.tasks, need(source), *more])

    def at(self, day: date, clock: str = "00:00:00", zone: str | None = None) -> dict:
        """A dateTimeTimeZone to write; the zone defaults to the user's (Windows name)."""
        return {"dateTime": f"{day.isoformat()}T{clock}", "timeZone": zone or self.windows_zone}

    # --- output ---

    def say(self, text: str = "") -> None:
        self.out(text)

    def conclude(self, text: str) -> None:
        """Print a ``=> `` line and keep it for the final summary."""
        self.conclusions.append((self.letter, text))
        self.out(f"=> {text}")

    @contextlib.contextmanager
    def step(self, label: str) -> Iterator[None]:
        """Run one part of an experiment; when it fails, say so there and let the rest go on."""
        self.say(label)
        try:
            yield
        except httpx.TransportError:
            raise  # a network failure ends the whole run
        except Skip as skip:
            self.say(f"  skipped: {skip}")
        except Exception as exc:
            self.conclude(f"{label}: the probe failed here: {failure(exc)}")

    # --- requests ---

    def _check(self, method: str, url: str, json: Any) -> None:
        """The one place that decides whether a request may be sent; raises before it is."""
        path = url.partition("?")[0]
        dotted = bool({"..", "."} & set(path.split("/")))  # an id must never climb out of a path
        shown = f"{method} {place(path, self.aliases)}"
        shown += " (with a '.' or '..' segment)" if dotted else ""
        if method == "GET":
            if not dotted and (url == LISTS or url.startswith((f"{LISTS}/", f"{GRAPH}/"))):
                return
            raise Refused(f"{shown}: not a To Do address on {GRAPH}")
        temp, well_formed = self.temp_path, not (dotted or set("?#\\%") & set(url))
        inside = bool(self.temp_id) and (url == temp or url.startswith(f"{temp}/"))
        if inside and method == "PATCH" and url == temp:
            inside = _probe_name(json)  # a rename must keep the prefix --cleanup looks for
        creating = not self.temp_id and method == "POST" and url == LISTS and _probe_name(json)
        allowed = method in ("POST", "PATCH", "DELETE") and not self.read_only and well_formed
        if not (allowed and (inside or creating)):
            raise Refused(f"{shown} is not a write inside the probe's temporary list")

    async def _send(
        self,
        method: str,
        url: str,
        params: dict[str, str] | None = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
    ) -> Reply:
        """Send without the guard. The only retry: throttled (429/503/504), at most 3 times."""
        for attempt in range(MAX_RETRIES + 1):
            response = await self.client.request(
                method, url, params=params or None, json=json, headers=headers
            )
            self.sent += 1
            if response.status_code not in THROTTLED:
                break
            retry_after = response.headers.get("Retry-After")
            self.throttled.append((response.status_code, retry_after))
            if attempt < MAX_RETRIES:
                wait, retry = _wait(retry_after), f"retry {attempt + 1} of {MAX_RETRIES}"
                told = f"{response.status_code}, Retry-After {retry_after or 'absent'}"
                self.say(f"  (throttled: {told}; waiting {wait:g} s before {retry})")
                await self.sleep(wait)
        return Reply.of(response)

    async def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
    ) -> Reply:
        """Send one request through the guard and return the answer; prints nothing."""
        self._check(method, url, json)
        return await self._send(method, url, params, json, headers)

    async def call(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
        show: tuple[str, ...] = (),
        dump: bool = False,
        listing: bool = False,
        reply_headers: tuple[str, ...] = (),
    ) -> Reply:
        """Send one request and print it together with its answer."""
        self.say(f"{method} {address(path, params, self.aliases)}")
        for name, value in (headers or {}).items():
            self.say(f"  header {name}: {value}")
        if json is not None:
            self.say(f"  body: {compact(json)}")
        reply = await self.request(method, path, params=params, json=json, headers=headers)
        self.say(reply.line(show, dump=dump, listing=listing, headers=reply_headers))
        return reply

    async def create(self, body: dict, show: tuple[str, ...] = (), *, dump: bool = False) -> Reply:
        """POST a task into the temp list and print the exchange."""
        return await self.call("POST", self.tasks, json=body, show=show, dump=dump)

    async def pages(self, path: str, *, params: dict[str, str] | None = None) -> Listing:
        """GET a collection and follow its @odata.nextLink to the end; prints nothing."""
        listing, url = Listing(), path
        while True:
            reply = await self.request("GET", url, params=params if url == path else None)
            listing.replies.append(reply)
            if not reply.ok:
                listing.problem = f"page {len(listing.replies)} answered {reply.outcome}"
                break
            delta, url = reply.get("@odata.deltaLink"), reply.get("@odata.nextLink")
            listing.delta_link = delta if isinstance(delta, str) else None
            if url is None:
                break
            repeated = url in listing.links
            listing.links.append(str(url))
            if not isinstance(url, str) or not url.startswith(f"{GRAPH}/"):
                listing.problem = "a nextLink points outside the Graph v1.0 base; not followed"
            elif repeated:
                listing.problem = "the same nextLink came back twice"
            elif len(listing.replies) >= MAX_PAGES:
                listing.problem = f"stopped after {MAX_PAGES} pages"
            if listing.problem:
                break
        return listing

    async def delete_probe_list(self, item: dict) -> Reply:
        """Delete a leftover probe list: only --cleanup calls this.

        It does not go through the guard (there is no temp list in that mode), so it checks
        the name itself: nothing is sent unless the list's name starts with the probe prefix.
        """
        list_id = item.get("id")
        usable = isinstance(list_id, str) and list_id and not set("/?#") & set(list_id)
        if not (_probe_name(item) and usable) or self.read_only:
            raise Refused("only a list whose name starts with the probe prefix may be deleted")
        return await self._send("DELETE", f"{LISTS}/{list_id}")
