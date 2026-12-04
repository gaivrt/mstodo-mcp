"""Tests for Graph date handling. The due-date round trip is the property that matters most."""

from datetime import UTC, date, datetime, time
from types import SimpleNamespace
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest
from tzlocal import windows_tz

from mstodo_mcp import dates
from mstodo_mcp.dates import (
    decode_date,
    decode_datetime,
    encode_date,
    encode_datetime,
    graph_zone_name,
    parse_date,
    parse_local_datetime,
    user_zone,
)

SHANGHAI = ZoneInfo("Asia/Shanghai")
NEW_YORK = ZoneInfo("America/New_York")
BERLIN = ZoneInfo("Europe/Berlin")
TODAY = date(2026, 12, 3)

# Zone names the fake service below understands. They are spelled out here instead of being
# borrowed from tzlocal so that the tests also pin the exact names we send.
SERVICE_ZONES = {
    "China Standard Time": "Asia/Shanghai",
    "Eastern Standard Time": "America/New_York",
    "W. Europe Standard Time": "Europe/Berlin",
    "UTC": "UTC",
    "Line Islands Standard Time": "Pacific/Kiritimati",
    "Cuba Standard Time": "America/Havana",
}


def graph_reply(payload: dict[str, str], *, date_only: bool = False) -> dict[str, str]:
    """Mimic Graph: read the payload in its own zone, answer in UTC with seven decimals.

    ``date_only`` models dueDateTime, which the service pins to 00:00 of that day in the zone.
    """
    zone = ZoneInfo(SERVICE_ZONES[payload["timeZone"]])
    local = datetime.fromisoformat(payload["dateTime"]).replace(tzinfo=zone)
    if date_only:
        local = datetime.combine(local.date(), time(), tzinfo=zone)
    as_utc = local.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.0000000")
    return {"dateTime": as_utc, "timeZone": "UTC"}


# --- due dates -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("zone_name", "due"),
    [
        ("Asia/Shanghai", date(2026, 12, 5)),
        ("America/New_York", date(2026, 12, 5)),
        ("America/New_York", date(2026, 3, 8)),  # DST starts
        ("America/New_York", date(2026, 11, 1)),  # DST ends
        ("Europe/Berlin", date(2026, 3, 29)),  # DST starts
        ("Europe/Berlin", date(2026, 10, 25)),  # DST ends
        ("UTC", date(2026, 12, 31)),
        ("Pacific/Kiritimati", date(2027, 1, 1)),  # UTC+14
        ("America/Havana", date(2026, 3, 8)),  # DST starts at 00:00: this day has no midnight
    ],
)
def test_due_date_round_trip(zone_name: str, due: date) -> None:
    zone = ZoneInfo(zone_name)
    stored = graph_reply(encode_date(due, zone), date_only=True)
    assert decode_date(stored, zone) == due


def test_fake_service_reproduces_the_documented_example() -> None:
    stored = graph_reply(encode_date(date(2026, 12, 5), SHANGHAI), date_only=True)
    assert stored == {"dateTime": "2026-12-04T16:00:00.0000000", "timeZone": "UTC"}


def test_encode_date_sends_local_midnight_under_the_windows_zone_name() -> None:
    assert encode_date(date(2026, 12, 5), SHANGHAI) == {
        "dateTime": "2026-12-05T00:00:00",
        "timeZone": "China Standard Time",
    }


def test_decode_date_documented_example() -> None:
    # A UTC+8 user's due date of 5 December is returned as 16:00 UTC on the 4th.
    value = {"dateTime": "2026-12-04T16:00:00.0000000", "timeZone": "UTC"}
    assert decode_date(value, SHANGHAI) == date(2026, 12, 5)


def test_decode_date_written_as_utc_midnight_by_another_client() -> None:
    # A client that hardcodes UTC stores 00:00 UTC, which is still 4 December in New York.
    # The official To Do apps show the 4th there too, so that is the answer to agree with.
    value = {"dateTime": "2026-12-05T00:00:00.0000000", "timeZone": "UTC"}
    assert decode_date(value, NEW_YORK) == date(2026, 12, 4)


# --- moments (reminders) -------------------------------------------------------------------


def test_decode_datetime_converts_to_the_user_zone() -> None:
    value = {"dateTime": "2026-12-05T01:30:00.0000000", "timeZone": "UTC"}
    moment = decode_datetime(value, SHANGHAI)
    assert moment == datetime(2026, 12, 5, 9, 30, tzinfo=SHANGHAI)
    assert moment.tzinfo is SHANGHAI


@pytest.mark.parametrize("zone_name", ["China Standard Time", "Asia/Shanghai"])
def test_decode_datetime_reads_windows_and_iana_zone_names(zone_name: str) -> None:
    value = {"dateTime": "2026-12-05T09:30:00.0000000", "timeZone": zone_name}
    moment = decode_datetime(value, NEW_YORK)
    assert moment == datetime(2026, 12, 4, 20, 30, tzinfo=NEW_YORK)
    assert moment.tzinfo is NEW_YORK


def test_decode_datetime_parses_seven_decimal_places() -> None:
    value = {"dateTime": "2026-12-05T01:30:15.1234567", "timeZone": "UTC"}
    expected = datetime(2026, 12, 5, 1, 30, 15, 123456, tzinfo=UTC)
    assert decode_datetime(value, ZoneInfo("UTC")) == expected


def test_decode_datetime_rejects_unknown_zone_names() -> None:
    value = {"dateTime": "2026-12-05T09:30:00.0000000", "timeZone": "Mars Standard Time"}
    with pytest.raises(ValueError, match="Mars Standard Time"):
        decode_datetime(value, SHANGHAI)


@pytest.mark.parametrize("value", [None, {}, {"timeZone": "UTC"}, {"dateTime": None}])
def test_missing_values_decode_to_none(value: dict | None) -> None:
    assert decode_datetime(value, SHANGHAI) is None
    assert decode_date(value, SHANGHAI) is None


def test_encode_datetime_writes_wall_time_in_the_user_zone() -> None:
    moment = datetime(2026, 12, 5, 1, 30, tzinfo=UTC)
    assert encode_datetime(moment, SHANGHAI) == {
        "dateTime": "2026-12-05T09:30:00",
        "timeZone": "China Standard Time",
    }


def test_encode_datetime_takes_naive_values_as_already_local() -> None:
    assert encode_datetime(datetime(2026, 12, 5, 9, 30), SHANGHAI) == {
        "dateTime": "2026-12-05T09:30:00",
        "timeZone": "China Standard Time",
    }


@pytest.mark.parametrize("day", [date(2026, 3, 29), date(2026, 7, 1), date(2026, 10, 25)])
def test_reminder_round_trip(day: date) -> None:
    reminder = datetime.combine(day, time(9, 30), tzinfo=BERLIN)
    stored = graph_reply(encode_datetime(reminder, BERLIN))
    assert decode_datetime(stored, BERLIN) == reminder


# --- zone names ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("iana", "expected"),
    [
        ("Asia/Shanghai", "China Standard Time"),
        ("America/New_York", "Eastern Standard Time"),
        ("UTC", "UTC"),
    ],
)
def test_graph_zone_name_prefers_the_windows_name(iana: str, expected: str) -> None:
    assert graph_zone_name(ZoneInfo(iana)) == expected


def test_graph_zone_name_falls_back_to_the_iana_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(windows_tz.tz_win, "Asia/Shanghai")
    assert graph_zone_name(SHANGHAI) == "Asia/Shanghai"


def test_user_zone_uses_the_override() -> None:
    assert user_zone("America/New_York") == NEW_YORK


@pytest.mark.parametrize("name", ["Mars/Phobos", "China Standard Time", "asia/shanghai", "America"])
def test_user_zone_rejects_names_that_are_not_iana_zones(name: str) -> None:
    with pytest.raises(ValueError) as error:
        user_zone(name)
    message = str(error.value)
    assert repr(name) in message
    assert "MSTODO_TIMEZONE" in message
    assert "'Asia/Shanghai'" in message  # the example of a valid name


@pytest.mark.parametrize("override", [None, ""])
def test_user_zone_detects_the_system_zone_without_an_override(
    monkeypatch: pytest.MonkeyPatch, override: str | None
) -> None:
    monkeypatch.setattr(dates, "get_localzone", lambda: BERLIN)
    assert user_zone(override) is BERLIN


NO_SYSTEM_ZONE = (
    "Could not determine the system time zone. Set MSTODO_TIMEZONE to an IANA time zone name "
    "such as 'Asia/Shanghai' or 'America/New_York'."
)


@pytest.mark.parametrize(
    "failure",
    [
        ZoneInfoNotFoundError("Multiple conflicting time zone configurations found"),
        LookupError("Can not find Windows timezone configuration"),
    ],
)
def test_user_zone_reports_a_system_zone_that_cannot_be_detected(
    monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    def fail() -> ZoneInfo:
        raise failure

    monkeypatch.setattr(dates, "get_localzone", fail)
    with pytest.raises(ValueError) as error:
        user_zone()
    assert str(error.value) == NO_SYSTEM_ZONE
    assert error.value.__cause__ is failure
    assert user_zone("Asia/Shanghai") == SHANGHAI  # the way out it suggests still works


@pytest.mark.parametrize(
    "unnamed",
    [
        SimpleNamespace(key="local"),  # stands for tzlocal's ZoneInfo.from_file(..., key="local")
        UTC,  # tzlocal's last resort: datetime.timezone.utc, which has no key at all
    ],
)
def test_user_zone_rejects_a_system_zone_without_an_iana_name(
    monkeypatch: pytest.MonkeyPatch, unnamed: object
) -> None:
    monkeypatch.setattr(dates, "get_localzone", lambda: unnamed)
    with pytest.raises(ValueError) as error:
        user_zone()
    assert str(error.value) == NO_SYSTEM_ZONE


# --- parsing user input --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-12-05", date(2026, 12, 5)),
        ("today", TODAY),
        ("tomorrow", date(2026, 12, 4)),
        ("+0d", TODAY),
        ("+3d", date(2026, 12, 6)),
        ("+30d", date(2027, 1, 2)),
        ("  Tomorrow\n", date(2026, 12, 4)),
        ("TODAY", TODAY),
        ("+3D", date(2026, 12, 6)),
    ],
)
def test_parse_date(text: str, expected: date) -> None:
    assert parse_date(text, SHANGHAI, today=TODAY) == expected


def test_parse_date_defaults_to_the_current_date_in_the_zone() -> None:
    ahead, behind = ZoneInfo("Pacific/Kiritimati"), ZoneInfo("Etc/GMT+12")  # 26 hours apart
    before = datetime.now(ahead).date()
    assert before <= parse_date("today", ahead) <= datetime.now(ahead).date()
    assert parse_date("today", behind) < parse_date("today", ahead)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "yesterday",
        "next week",
        "2026-13-01",
        "2026-02-30",
        "2026-12-5",
        "12/05/2026",
        "+3",
        "3d",
        "-1d",
        "+1.5d",
        "+99999999999d",
        "2026-12-05 09:00",
    ],
)
def test_parse_date_rejects_other_input(text: str) -> None:
    with pytest.raises(ValueError) as error:
        parse_date(text, SHANGHAI, today=TODAY)
    message = str(error.value)
    assert repr(text) in message
    for form in ("YYYY-MM-DD", "today", "tomorrow", "+Nd"):
        assert form in message


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-12-05 09:00", datetime(2026, 12, 5, 9, 0)),
        ("2026-12-05T09:00", datetime(2026, 12, 5, 9, 0)),
        ("2026-12-05T09:00:30", datetime(2026, 12, 5, 9, 0, 30)),
        ("2026-12-05t09:00", datetime(2026, 12, 5, 9, 0)),
        ("tomorrow 09:00", datetime(2026, 12, 4, 9, 0)),
        ("today 23:59", datetime(2026, 12, 3, 23, 59)),
        ("+2d 07:15", datetime(2026, 12, 5, 7, 15)),
        ("  Tomorrow 09:00\n", datetime(2026, 12, 4, 9, 0)),
    ],
)
def test_parse_local_datetime_reads_wall_time_in_the_zone(text: str, expected: datetime) -> None:
    moment = parse_local_datetime(text, NEW_YORK, today=TODAY)
    assert moment == expected.replace(tzinfo=NEW_YORK)
    assert moment.tzinfo is NEW_YORK


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-12-05T09:00:00Z", datetime(2026, 12, 5, 17, 0)),
        ("2026-12-05t09:00:00z", datetime(2026, 12, 5, 17, 0)),
        ("2026-12-05T09:00+01:00", datetime(2026, 12, 5, 16, 0)),
        ("2026-12-05T20:30:00-05:00", datetime(2026, 12, 6, 9, 30)),
    ],
)
def test_parse_local_datetime_converts_explicit_offsets(text: str, expected: datetime) -> None:
    moment = parse_local_datetime(text, SHANGHAI, today=TODAY)
    assert moment == expected.replace(tzinfo=SHANGHAI)
    assert moment.tzinfo is SHANGHAI


@pytest.mark.parametrize(
    "text",
    [
        "",
        "2026-12-05",
        "09:00",
        "tomorrow",
        "tomorrow 9am",
        "tomorrow 25:00",
        "yesterday 09:00",
        "next monday 09:00",
        "2026-02-30 09:00",
        "2026-12-05T09:00 pm",
    ],
)
def test_parse_local_datetime_rejects_other_input(text: str) -> None:
    with pytest.raises(ValueError) as error:
        parse_local_datetime(text, SHANGHAI, today=TODAY)
    message = str(error.value)
    assert repr(text) in message
    for form in ("YYYY-MM-DD HH:MM", "YYYY-MM-DDTHH:MM[:SS]", "tomorrow 09:00"):
        assert form in message
