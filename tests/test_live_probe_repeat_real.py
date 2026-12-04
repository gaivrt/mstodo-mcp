"""The follow-up run against the fake: the verdicts that the real service was given.

``REAL`` holds, word for word, what the summary of the run against the real service on
2026-12-04 says of its parts about repeating tasks: 1, 2, 3 and 6. The fake, set to the minute
of that run, has to lead the probe to the same lines. One line of part 2 is left out, the read
with a Prefer header: the fake ignores that header.
"""

from datetime import UTC, datetime

import pytest
from fake_helpers import fake_fixture  # noqa: F401
from test_live_probe import TROUBLE, seed
from test_live_probe_repeat import follow

pytestmark = pytest.mark.anyio

RUN_AT = datetime(2026, 12, 3, 21, 17, 28, tzinfo=UTC)  # 05:17 on Friday the 4th in Shanghai
PREFER = "a repeating task read with Prefer: "
REAL = {
    "1. Repeating tasks on create: rule by request shape": [
        (
            "D = Fri 2026-12-04 is the due date asked for; a verdict compares it with the due "
            "date that came back, taken as a calendar date in the user's zone"
        ),
        (
            "request shapes (d, e and f for the daily rule only): a = dueDateTime D, "
            "range.startDate D; b = like a, plus range.recurrenceTimeZone (the Windows name); c "
            "= like a, but startDate D-1; d = like b, with the IANA name in dueDateTime.timeZone "
            "and in recurrenceTimeZone; e = like b, without dueDateTime; f = like a, but "
            "dueDateTime D T00:00:00 in UTC"
        ),
        (
            "daily: a 1 day(s) late; b as asked; c as asked; d as asked; e as asked, at 08:00 "
            "instead of midnight; f as asked, at 08:00 instead of midnight"
        ),
        "every 2 days: a 2 day(s) late; b as asked; c 1 day(s) late",
        'weekly on 1 day (daysOfWeek ["friday"]): a as asked; b as asked; c as asked',
        ('weekly on 2 days (daysOfWeek ["friday","sunday"]): a as asked; b as asked; c as asked'),
        "monthly (dayOfMonth 4): a as asked; b as asked; c as asked",
        "yearly (dayOfMonth 4, month 12): a as asked; b as asked; c as asked",
        (
            "rules, out of 6, due on D at midnight in the user's zone: shape a 4, shape b 6, "
            "shape c 5"
        ),
    ],
    "2. PATCH on existing tasks": [
        "D = Fri 2026-12-04; the recurrences of this part are written in shape b",
        (
            "PATCH {recurrence} alone onto a plain task due D: accepted (200); afterwards: asked "
            "Fri 2026-12-04, got Fri 2026-12-04: as asked, at 08:00 instead of midnight; "
            'startDate 2026-12-04 (D), recurrenceTimeZone "UTC"'
        ),
        (
            "PATCH {dueDateTime D, recurrence} onto a plain task due D: accepted (200); "
            "afterwards: asked Fri 2026-12-04, got Fri 2026-12-04: as asked; startDate "
            '2026-12-04 (D), recurrenceTimeZone "UTC"'
        ),
        (
            "PATCH {dueDateTime D, recurrence} onto a plain task without a due date: accepted "
            "(200); afterwards: asked Fri 2026-12-04, got Fri 2026-12-04: as asked; startDate "
            '2026-12-04 (D), recurrenceTimeZone "UTC"'
        ),
        (
            "PATCH {dueDateTime D+3} alone onto a daily task due D: accepted (200); afterwards: "
            "asked Mon 2026-12-07, got Fri 2026-12-04: 3 day(s) early, at 08:00 instead of "
            'midnight; startDate 2026-12-04 (D), recurrenceTimeZone "UTC"'
        ),
        (
            "PATCH {dueDateTime D+3, recurrence with startDate D+3} onto a daily task due D: "
            "accepted (200); afterwards: asked Mon 2026-12-07, got Sat 2026-12-05: 2 day(s) "
            'early; startDate 2026-12-07 (D+3), recurrenceTimeZone "UTC"'
        ),
        (
            "PATCH {recurrence: weekly on saturday, startDate D} alone onto a daily task due D, "
            "D+1 (the first saturday) taken as asked: accepted (200); afterwards: asked Sat "
            "2026-12-05, got Sat 2026-12-05: as asked, at 08:00 instead of midnight; startDate "
            '2026-12-05 (D+1), recurrenceTimeZone "UTC"'
        ),
        (
            "completing a daily task due D with PATCH status completed: accepted (200); the task "
            "stays open, D+1 taken as asked: asked Sat 2026-12-05, got Sat 2026-12-05: as asked; "
            'startDate 2026-12-04 (D), recurrenceTimeZone "UTC"'
        ),
        (
            "the completed copy that this left in the list: due date: asked Fri 2026-12-04, got "
            "Fri 2026-12-04: as asked; completion date, D taken as asked: asked Fri 2026-12-04, "
            "got Fri 2026-12-04: as asked; recurrence present: yes"
        ),
    ],
    "3. Copying a repeating task": [
        (
            "copying the daily task part 1 created in shape b: accepted (201); due date, the "
            "original's taken as asked: asked Fri 2026-12-04, got Fri 2026-12-04: as asked; "
            'startDate 2026-12-04 (D), recurrenceTimeZone "UTC"; pattern equal to the '
            "original's: yes"
        ),
        (
            "copying the weekly on 2 days task part 1 created in shape b: accepted (201); due "
            "date, the original's taken as asked: asked Fri 2026-12-04, got Fri 2026-12-04: as "
            'asked; startDate 2026-12-04 (D), recurrenceTimeZone "UTC"; pattern equal to the '
            "original's: yes"
        ),
    ],
    "6. The daily rule in a zone west of UTC": [
        (
            "daily, written in Pacific Standard Time (UTC-0800) and judged as a date in that "
            "zone: a as asked; b as asked"
        ),
    ],
}


def verdicts(report: str) -> dict[str, list[str]]:
    """The verdicts in the summary of a report, by the heading of their part."""
    parts: dict[str, list[str]] = {}
    for line in report.split("== Summary ==\n")[1].splitlines():
        if line.startswith("  => "):
            parts[next(reversed(parts))].append(line.removeprefix("  => "))
        else:
            parts[line] = []  # the heading of a part, or one of the lines after the last part
    return parts


async def test_the_fake_leads_the_follow_up_to_the_verdicts_of_the_real_run(fake):
    seed(fake)
    fake.now = RUN_AT
    ok, report, _, _ = await follow(fake, now=RUN_AT)
    assert ok and [text for text in TROUBLE if text in report] == []
    told = verdicts(report)
    assert any(line.startswith(PREFER) for line in told["2. PATCH on existing tasks"])
    for part, real in REAL.items():
        assert [line for line in told[part] if not line.startswith(PREFER)] == real, part
