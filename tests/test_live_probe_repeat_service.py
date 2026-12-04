"""The follow-up run against a service in front of the fake: the verdicts in its report.

The fake answers a repeating task as real Graph was seen to, so a run against it shows one
verdict per request. Here a service in front of it answers the repeating tasks of parts 1 and 6
itself, worded as Graph words them and due on other dates, and it may refuse requests. So the
verdicts of a whole run (late, early, rejected) and a run after rejected steps are covered too.
"""

import json
from datetime import UTC, datetime, timedelta, tzinfo

import httpx
import probe_exp_repeat
import pytest
from fake_helpers import fake_fixture  # noqa: F401
from probe_exp_repeat import FAILED
from test_live_probe import TROUBLE, ZONE
from test_live_probe_accepting import concluded
from test_live_probe_failures import Hook
from test_live_probe_repeat import ENDED, check_requests, follow
from test_live_probe_repeat_verdicts import LOS_ANGELES, at, task

pytestmark = pytest.mark.anyio

RULES = {  # how the summary names the rules of part 1 when D is Thursday 2026-12-03
    "daily": "daily: ",
    "every 2 days": "every 2 days: ",
    "weekly on 1 day": 'weekly on 1 day (daysOfWeek ["thursday"]): ',
    "weekly on 2 days": 'weekly on 2 days (daysOfWeek ["thursday","saturday"]): ',
    "monthly": "monthly (dayOfMonth 3): ",
    "yearly": "yearly (dayOfMonth 3, month 12): ",
}
EXACT = "rules, out of 6, due on D at midnight in the user's zone: "
WEST = "daily, written in Pacific Standard Time (UTC-0800) and judged as a date in that zone: "
INLINE = "five checklistItems (the third with isChecked true) and one linkedResources entry inline"
NO = {"error": {"code": "invalidRequest", "message": "Invalid request"}}
REFUSED, WHY = "rejected (400 invalidRequest)", "rejected (400 invalidRequest: Invalid request)"


def utc(days: int, zone: tzinfo = ZONE) -> str:
    """Midnight in ``zone``, ``days`` after D, the way Graph writes it in UTC."""
    moment = datetime(2026, 12, 3, tzinfo=zone) + timedelta(days=days)
    return f"{moment.astimezone(UTC):%Y-%m-%dT%H:%M:%S}.0000000"


# A service that would read range.startDate as midnight UTC: how many days after D it keeps
# each rule due in the shapes a, b and c.
LATE = {
    "daily": (1, 0, 0),
    "every 2 days": (2, 0, 1),
    "weekly on 1 day": (7, 0, 0),
    "weekly on 2 days": (2, 0, 0),
    "monthly": (31, 0, 0),
    "yearly": (365, 0, 0),
}
# By the title of the task: the due date that service keeps, in UTC; None when it rejects it.
KEPT = {
    f"repeat {name} {letter}": utc(days)
    for name, late in LATE.items()
    for letter, days in zip("abc", late, strict=True)
} | {
    "repeat daily d": None,
    "repeat daily e": "2026-12-03T00:00:00.0000000",  # midnight UTC is 08:00 in Shanghai
    "repeat daily f": "2026-12-03T00:00:00.0000000",
    "repeat west a": utc(-1, LOS_ANGELES),
    "repeat west b": utc(0, LOS_ANGELES),
}


def service(*refused: bytes) -> Hook:
    """A service in front of the fake, for answers the fake does not give.

    It answers the creation of every task KEPT names, and each GET of such a task, as Graph
    words a repeating task. A request whose body holds one of ``refused`` is rejected.
    """

    def hook(request: httpx.Request, number: int) -> httpx.Response | None:
        if any(word in request.content for word in refused):
            return httpx.Response(400, json=NO)
        last = request.url.path.rsplit("/", 1)[-1]
        creating = request.method == "POST" and last == "tasks"
        title = json.loads(request.content)["title"] if creating else last.replace("-", " ")
        if title not in KEPT:
            return None
        if KEPT[title] is None:
            return httpx.Response(400, json=NO)
        kept = task(at(KEPT[title]), id=title.replace(" ", "-"))
        return httpx.Response(201 if creating else 200, json=kept)

    return hook


MISSING = service()  # it accepts what the fake accepts, and misses some of the asked dates
STRICT = service(b'"recurrenceTimeZone"', b'"checklistItems"')  # no zone, no inline steps


@pytest.mark.parametrize("hook", [MISSING, STRICT], ids=["dates missed", "requests refused"])
async def test_with_such_a_service_too_every_request_follows_from_the_answers(fake, hook):
    ok, report, seen, waits = await follow(fake, hook)
    assert ok and [text for text in TROUBLE if text in report] == []
    check_requests(seen, waits)
    assert len(seen) <= 90  # the budget of a run, also when steps are made up for


async def test_the_verdicts_say_how_far_each_shape_is_from_the_asked_date(fake):
    ok, report, _, _ = await follow(fake, MISSING)
    assert ok
    rest, off = "b as asked; c as asked", "as asked, at 08:00 instead of midnight"
    told = {
        RULES["daily"]: f"a 1 day(s) late; {rest}; d {REFUSED}; e {off}; f {off}",
        RULES["every 2 days"]: "a 2 day(s) late; b as asked; c 1 day(s) late",
        RULES["weekly on 1 day"]: f"a 7 day(s) late; {rest}",
        RULES["weekly on 2 days"]: f"a 2 day(s) late; {rest}",
        RULES["monthly"]: f"a 31 day(s) late; {rest}",
        RULES["yearly"]: f"a 365 day(s) late; {rest}",
        EXACT: "shape a 0, shape b 6, shape c 5",
        WEST: "a 1 day(s) early; b as asked",
    }
    assert {about: concluded(report, about) for about in told} == told


async def test_a_service_that_refuses_the_zone_and_inline_steps_does_not_stop_the_run(fake):
    ok, report, seen, _ = await follow(fake, STRICT)
    assert ok and report.endswith(ENDED)
    for about in RULES.values():  # every shape b was rejected, the other shapes have verdicts
        assert concluded(report, about).split("; ")[1] == f"b {REFUSED}"
    assert concluded(report, RULES["yearly"]) == f"a 365 day(s) late; b {REFUSED}; c as asked"
    assert concluded(report, EXACT) == "shape a 0, shape b 0, shape c 5"
    assert concluded(report, WEST) == f"a 1 day(s) early; b {REFUSED}"
    # Part 2 goes on in shape a: no request of it names the zone of the recurrence.
    shape = "are written in shape a, because part 1 saw the service reject shape b"
    assert concluded(report, "D = Thu 2026-12-03; the recurrences of this part ") == shape
    patches = [e.body for e in seen if e.method == "PATCH"]
    assert len(patches) == 7 and "recurrenceTimeZone" not in json.dumps(patches)
    # A copy always names the zone, so both copies are rejected; so are the inline steps.
    for name in ("daily", "weekly on 2 days"):
        assert concluded(report, f"copying the {name} task part 1 created in shape a: ") == WHY
    assert concluded(report, f"{INLINE} on create: ") == WHY
    without = "the same five checklistItems inline, without the link, on create: "
    assert concluded(report, without) == WHY
    made = "made here with 2 steps and 1 link (part 4 left none)"
    assert concluded(report, "the task read in this part: ") == made


async def test_a_failure_while_wording_an_answer_costs_only_that_verdict(fake, monkeypatch):
    def broken(*_: object) -> str:
        raise ValueError("no words")

    monkeypatch.setattr(probe_exp_repeat, "state", broken)
    ok, report, _, _ = await follow(fake, MISSING)
    assert ok and report.endswith(ENDED)
    created = len(KEPT) - 1  # all but the one that was rejected: each is worded, and fails there
    failed = "the probe failed here: ValueError: no words at test_live_probe_repeat_service.py:"
    assert report.count(failed) == 2 * created  # in the section of the case and in the summary
    assert concluded(report, RULES["every 2 days"]) == f"a {FAILED}; b {FAILED}; c {FAILED}"
    assert concluded(report, RULES["daily"]).split("; ")[3] == f"d {REFUSED}"
    assert concluded(report, WEST) == f"a {FAILED}; b {FAILED}"
    # The parts after it find no task of part 1 and say so.
    prefer = 'a repeating task read with Prefer: outlook.timezone="China Standard Time": '
    assert concluded(report, prefer) == "not run, part 1 left no daily task in shape b"
    for name in ("daily", "weekly on 2 days"):
        about = f"copying the {name} task part 1 created in shape b: "
        assert concluded(report, about) == "not run, part 1 left no such task"
