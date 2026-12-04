"""Fixtures and helpers shared by the test_fake_*.py files, which pin down the fake Graph service.

A test module gets the fixtures by importing ``fake_fixture`` and ``api_fixture``; its tests then
ask for ``fake`` and ``api``.
"""

from datetime import UTC, datetime

import httpx
import pytest
from fake_graph import FakeGraph

BASE = "https://graph.microsoft.com/v1.0"
NOW = datetime(2026, 12, 3, 8, 30, 15, 123456, tzinfo=UTC)  # where the fake's clock starts
STAMP = "2026-12-03T08:30:15.1234560Z"  # NOW as Graph writes a timestamp
CST = "China Standard Time"
EST = "Eastern Standard Time"
PST = "Pacific Standard Time"
GHOST = "A" * 120  # well-formed id that does not exist
# What Graph fills a returned recurrence pattern up with, whatever its type.
FILLER = {
    "month": 0,
    "dayOfMonth": 0,
    "daysOfWeek": [],
    "firstDayOfWeek": "sunday",
    "index": "first",
}


@pytest.fixture(name="fake")
def fake_fixture() -> FakeGraph:
    return FakeGraph(now=NOW)


@pytest.fixture(name="api")
async def api_fixture(fake: FakeGraph):
    """An HTTP client that reaches the fake with a valid token."""
    headers = {"Authorization": f"Bearer {fake.get_token()}"}
    async with httpx.AsyncClient(
        transport=fake.transport, base_url=BASE, headers=headers
    ) as client:
        yield client


def at(text: str, zone: str = "UTC") -> dict:
    return {"dateTime": text, "timeZone": zone}


def utc(text: str) -> dict:
    return {"dateTime": text, "timeZone": "UTC"}


def recurring(
    kind: str, start: str, zone: str | None = None, *, interval: int = 1, **named
) -> dict:
    """A recurrence as it is written: from ``start``, in ``zone`` when the range names one.

    ``named`` is what the pattern says of its days: daysOfWeek, dayOfMonth, month.
    """
    span = {"type": "noEnd", "startDate": start} | ({"recurrenceTimeZone": zone} if zone else {})
    return {"pattern": {"type": kind, "interval": interval, **named}, "range": span}


def kept(kind: str, start: str, zone: str = "UTC", *, interval: int = 1, **named) -> dict:
    """A recurrence as Graph returns it: every key filled in, the zone UTC whenever it is read.

    The answer to a write names the zone that the due date was written in instead.
    """
    span = {"type": "noEnd", "startDate": start, "endDate": "0001-01-01"}
    span |= {"recurrenceTimeZone": zone, "numberOfOccurrences": 0}
    return {"pattern": {"type": kind, "interval": interval} | FILLER | named, "range": span}


def error_of(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


async def ids_of(api: httpx.AsyncClient, url: str, **params) -> list[str]:
    response = await api.get(url, params=params or None)
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["value"]]
