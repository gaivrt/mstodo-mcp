"""The completion date of a task, in the forms real Graph reported it on 2026-12-04.

The probe ran at 03:31 in Asia/Shanghai, which was 19:31 UTC on 2026-12-03: the local date and
the UTC date differed, so the forms can be told apart.
"""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from mstodo_mcp.dates import decode_completed

SHANGHAI = ZoneInfo("Asia/Shanghai")
NEW_YORK = ZoneInfo("America/New_York")


def utc(text: str) -> dict:
    return {"dateTime": text, "timeZone": "UTC"}


def changed(text: str) -> datetime:
    """The last change of a task, a moment given in UTC as Graph gives it."""
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


LATER = changed("2026-12-09T08:00:00")  # on another UTC date than any stamp here


def test_the_stamp_of_a_completed_task_is_midnight_utc_and_read_as_written():
    """PATCH status completed: midnight UTC of the UTC date; so it is read after a later change."""
    stamp = utc("2026-12-03T00:00:00.0000000")
    assert decode_completed(stamp, LATER, SHANGHAI) == date(2026, 12, 3)
    assert decode_completed(stamp, LATER, NEW_YORK) == date(2026, 12, 3)  # its instant: the 2nd


def test_a_task_last_changed_on_the_utc_date_of_its_stamp_was_completed_on_the_day_of_that_change():
    """The probe's own case: completed at 03:31 on the 4th in Shanghai, stamped with the 3rd."""
    stamp, when = utc("2026-12-03T00:00:00.0000000"), changed("2026-12-03T19:31:08.5912345")
    assert decode_completed(stamp, when, SHANGHAI) == date(2026, 12, 4)
    assert decode_completed(stamp, when, NEW_YORK) == date(2026, 12, 3)  # 14:31 on the 3rd there


@pytest.mark.parametrize(
    ("zone", "stamp", "when", "day"),
    [
        # 01:00 on the 4th in Shanghai: today there, not yesterday.
        (SHANGHAI, "2026-12-03T00:00:00", "2026-12-03T17:00:00", date(2026, 12, 4)),
        # 20:00 on the 3rd in New York: today there, not tomorrow.
        (NEW_YORK, "2026-12-04T00:00:00", "2026-12-04T01:00:00", date(2026, 12, 3)),
        # The first and the last moment of the UTC date still tell the day.
        (NEW_YORK, "2026-12-04T00:00:00", "2026-12-04T00:00:00", date(2026, 12, 3)),
        (SHANGHAI, "2026-12-03T00:00:00", "2026-12-03T23:59:59.9999999", date(2026, 12, 4)),
        # A change on any other UTC date tells nothing of the completion: the date as written.
        (SHANGHAI, "2026-12-03T00:00:00", "2026-12-04T00:00:00", date(2026, 12, 3)),
        (NEW_YORK, "2026-12-04T00:00:00", "2026-12-05T01:00:00", date(2026, 12, 4)),
        (NEW_YORK, "2026-12-04T00:00:00", "2026-12-03T23:59:59", date(2026, 12, 4)),
    ],
)
def test_the_last_change_tells_the_day_only_on_the_utc_date_of_the_stamp(zone, stamp, when, day):
    assert decode_completed(utc(stamp), changed(when), zone) == day


def test_the_last_change_counts_in_whatever_zone_it_is_given():
    stamp = utc("2026-12-03T00:00:00.0000000")
    when = changed("2026-12-03T17:00:00").astimezone(SHANGHAI)  # as a task carries it
    assert decode_completed(stamp, when, SHANGHAI) == date(2026, 12, 4)


def test_the_stamp_on_the_copy_of_a_repeating_task_is_the_users_day():
    """Completing a repeating task: the completed copy carries midnight of the local date."""
    for when in (LATER, changed("2026-12-03T19:31:08"), changed("2026-12-04T05:00:00")):
        stamp = utc("2026-12-03T16:00:00.0000000")
        assert decode_completed(stamp, when, SHANGHAI) == date(2026, 12, 4)
        stamp = utc("2026-12-04T05:00:00.0000000")
        assert decode_completed(stamp, when, NEW_YORK) == date(2026, 12, 4)


def test_a_completion_date_written_on_create_is_the_day_that_was_written():
    """POST with "2026-12-03T00:00:00" China Standard Time: midnight of that day there."""
    stamp = utc("2026-12-02T16:00:00.0000000")
    assert decode_completed(stamp, LATER, SHANGHAI) == date(2026, 12, 3)
    assert decode_completed(stamp, changed("2026-12-02T20:00:00"), SHANGHAI) == date(2026, 12, 3)


def test_only_midnight_utc_itself_is_read_as_written():
    assert decode_completed(utc("2026-12-03T00:00:00"), LATER, NEW_YORK) == date(2026, 12, 3)
    stamp = utc("2026-12-03T00:00:01.0000000")
    assert decode_completed(stamp, LATER, NEW_YORK) == date(2026, 12, 2)
    stamp = utc("2026-12-03T05:00:00.0000000")
    assert decode_completed(stamp, LATER, NEW_YORK) == date(2026, 12, 3)


@pytest.mark.parametrize("value", [None, {}, {"timeZone": "UTC"}, {"dateTime": None}])
def test_a_task_that_is_not_completed_has_no_completion_date(value):
    assert decode_completed(value, LATER, SHANGHAI) is None
