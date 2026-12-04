"""The live probe's verdicts on answers that only the real service may give.

How the service stores dates, stamps a completion, rolls a recurring task over, clears a
field, pages a filtered read and takes back its own recurrence is what the probe is there to
find out. The fake shows one behaviour for each; these tests go through every wording the
verdict functions have, so that none runs for the first time on a live run.
"""

import json
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest
from fake_helpers import BASE, NOW
from probe_exp_content import _checked
from probe_exp_dates import cleared, explain
from probe_exp_done import stamped
from probe_exp_lifecycle import _differing, _rollover, _round_trip
from probe_exp_query import open_read
from probe_http import Listing, Session
from probe_report import Reply, compact

NIGHT = datetime(2026, 12, 2, 18, 0, tzinfo=UTC)  # 02:00 on 3 December in Shanghai


def session(now: datetime = NOW, zone: str = "Asia/Shanghai") -> Session:
    """A session that only tells the time: the verdict functions send nothing."""
    return Session(client=None, out=lambda line: None, zone=ZoneInfo(zone), now=now)


def at(text: str, zone: str = "UTC") -> dict:
    return {"dateTime": text, "timeZone": zone}


def reply(status: int, data: object = None, text: str = "") -> Reply:
    return Reply(status, httpx.Headers(), data, text)


def refused(status: int, code: str, message: str = "No.") -> Reply:
    return reply(status, {"error": {"code": code, "message": message}})


AFTERNOON = at("2026-12-03T15:30:00", "China Standard Time")  # 07:30 UTC
IN_TOKYO = at("2026-12-03T15:30:00", "Tokyo Standard Time")  # 06:30 UTC
UNREAD = "not interpreted by the probe"


@pytest.mark.parametrize(
    ("returned", "written", "verdict"),
    [
        (None, AFTERNOON, "absent"),
        ("2026-12-03", AFTERNOON, UNREAD),
        (at("2026-12-03T07:30:00Z"), AFTERNOON, UNREAD),
        (at("2026-12-03T07:30:00", "Not/AZone"), AFTERNOON, UNREAD),
        (at("2026-12-03T07:30:00", None), AFTERNOON, UNREAD),
        (at("2026-12-03T07:30:00.0000000"), AFTERNOON, "kept: the written instant"),
        (at("2026-12-03T15:30:00", "China Standard Time"), AFTERNOON, "kept: the written instant"),
        (at("2026-12-03T15:30:00", "Asia/Shanghai"), AFTERNOON, "kept: the written instant"),
        (at("2026-12-02T16:00:00.0000000"), AFTERNOON, "cut to midnight in the written zone"),
        (at("2026-12-02T15:00:00.0000000"), IN_TOKYO, "cut to midnight in the written zone"),
        (at("2026-12-03T00:00:00.0000000"), AFTERNOON, "moved to midnight UTC of the written date"),
        (at("2026-12-02T16:00:00.0000000"), IN_TOKYO, "moved to midnight of that date, user zone"),
        (at("2026-12-03T09:30:00"), AFTERNOON, "something else: +2.00 h from the written instant"),
        (at("2026-12-02T07:30:00"), AFTERNOON, "something else: -24.00 h from the written instant"),
    ],
)
def test_how_a_returned_time_relates_to_the_written_one(returned, written, verdict):
    assert explain(returned, written, session()) == verdict


@pytest.mark.parametrize(
    ("returned", "verdict"),
    [
        (None, "absent"),
        (at("yesterday"), UNREAD),
        (at("2026-12-02T00:00:00.0000000"), "midnight UTC of the current UTC date"),
        (at("2026-12-03T00:00:00.0000000"), "midnight UTC of the current local date"),
        (at("2026-12-02T16:00:00.0000000"), "local midnight of the current local date"),
        (at("2026-12-02T18:00:03.1234567"), "the current instant"),
        (at("2026-12-03T02:00:03", "China Standard Time"), "the current instant"),
        (at("2026-12-02T12:00:00.0000000"), "something else: -6.00 h from now"),
    ],
)
def test_a_completion_stamp_is_told_apart_while_the_local_and_the_utc_date_differ(
    returned, verdict
):
    assert stamped(returned, session(NIGHT)) == verdict


@pytest.mark.parametrize(
    ("zone", "candidates", "apart"),
    [
        ("Asia/Shanghai", 2, "they differ only between 00:00 and 08:00 local time"),
        ("Asia/Kolkata", 2, "they differ only between 00:00 and 05:30 local time"),
        ("America/New_York", 2, "they differ only between 19:00 and 24:00 local time"),
        ("UTC", 3, "they never differ in this zone"),
    ],
)
def test_completion_stamps_that_coincide_right_now_are_named_together(zone, candidates, apart):
    verdict = stamped(at("2026-12-03T00:00:00.0000000"), session(NOW, zone))
    assert verdict.startswith("midnight UTC of the current UTC date = midnight UTC of the ")
    assert verdict.count(" = ") == candidates - 1
    assert verdict.endswith(f" (the same instant right now; {apart})")


OPEN = {"id": "first", "status": "notStarted", "dueDateTime": at("2026-12-03T16:00:00.0000000")}
DONE = {"id": "first", "status": "completed"}
COPY = {"id": "second", "status": "completed"}
NEXT = {"id": "second", "status": "notStarted"}
DUE = 'its dueDateTime is now {"dateTime":"2026-12-03T16:00:00.0000000","timeZone":"UTC"}'


@pytest.mark.parametrize(
    ("tasks", "verdict"),
    [
        ([], "the original id is gone; 0 task(s) with its title remain"),
        ([NEXT], "the original id is gone; 1 task(s) with its title remain"),
        ([DONE], "the task is simply completed; no next occurrence is visible"),
        ([DONE, NEXT], "the original id is completed; 1 new task(s) carry on the series"),
        ([OPEN], f"the original id stays open and no completed copy is visible; {DUE}"),
        (
            [COPY, OPEN],
            f"the original id stays open and a completed copy with a new id is added; {DUE}",
        ),
    ],
)
def test_what_completing_a_recurring_task_left_in_the_list(tasks, verdict):
    assert _rollover(tasks, "first") == verdict


DAILY = {
    "pattern": {"type": "daily", "interval": 1},
    "range": {"type": "noEnd", "startDate": "2026-12-03"},
}
TASK = {"id": "t", "dueDateTime": at("2026-12-02T16:00:00.0000000"), "recurrence": DAILY}
NO_DUE = "Recurrence needs a due date."


@pytest.mark.parametrize(
    ("patch", "read", "verdict"),
    [
        (
            reply(200, {"id": "t"}),
            reply(200, {"id": "t"}),
            "accepted (200); afterwards: dueDateTime gone, recurrence gone",
        ),
        (
            reply(200, TASK),
            reply(200, TASK | {"dueDateTime": None}),
            "accepted (200); afterwards: dueDateTime gone, recurrence present",
        ),
        (
            reply(204),
            reply(200, TASK),
            "accepted (204); afterwards: dueDateTime present, recurrence present",
        ),
        (
            refused(400, "InvalidRequest", NO_DUE),
            reply(200, TASK),
            f"rejected (400 InvalidRequest: {NO_DUE}); "
            "afterwards: dueDateTime present, recurrence present",
        ),
        (
            reply(500, None, "upstream failure"),
            refused(404, "ErrorItemNotFound"),
            "rejected (500 (no error code): upstream failure); "
            "afterwards: not read (404 ErrorItemNotFound)",
        ),
    ],
)
def test_what_a_patch_with_null_did_and_what_the_task_has_afterwards(patch, read, verdict):
    assert cleared(patch, read, "dueDateTime", "recurrence") == verdict


# The baseline of the paged read: a, b, c and d are open, x and y are completed.
BASELINE = [{"id": name, "status": "notStarted"} for name in "abcd"]
BASELINE += [{"id": name, "status": "completed"} for name in "xy"]
EXACTLY = "exactly the 4 open tasks of the baseline:"


def paged(*pages: str, problem: str = "") -> Listing:
    """A read whose pages hold the tasks with these one-letter ids; a problem ends it early."""
    replies = [reply(200, {"value": [{"id": name} for name in page]}) for page in pages]
    return Listing(replies + ([refused(400, "BadRequest")] if problem else []), problem=problem)


def faults(missing: int, completed: int, foreign: int, twice: int) -> str:
    return (
        f"NO (missing: {missing}, completed among them: {completed}, "
        f"not in the baseline: {foreign}, returned twice: {twice})"
    )


@pytest.mark.parametrize(
    ("listing", "verdict"),
    [
        (paged("ab", "cd"), f"2 page(s) with 2, 2 item(s); {EXACTLY} yes"),
        (paged("ab", "cd", ""), f"3 page(s) with 2, 2, 0 item(s); {EXACTLY} yes"),
        (paged("abcd"), f"1 page(s) with 4 item(s); {EXACTLY} yes"),  # the page size ignored
        # a nextLink that lost the filter: the second page of all tasks
        (paged("ab", "cdxy"), f"2 page(s) with 2, 4 item(s); {EXACTLY} {faults(0, 2, 0, 0)}"),
        # a nextLink that lost its place: the first page again
        (paged("ab", "ab"), f"2 page(s) with 2, 2 item(s); {EXACTLY} {faults(2, 0, 0, 2)}"),
        (paged("ab", "cd?"), f"2 page(s) with 2, 3 item(s); {EXACTLY} {faults(0, 0, 1, 0)}"),
        (
            paged("ab", problem="page 2 answered 400 BadRequest"),
            f"1 page(s) with 2 item(s); {EXACTLY} {faults(2, 0, 0, 0)}; "
            "STOPPED EARLY: page 2 answered 400 BadRequest",
        ),
    ],
)
def test_how_the_paged_read_of_the_open_tasks_compares_with_the_baseline(listing, verdict):
    assert open_read(listing, BASELINE) == verdict


@pytest.mark.parametrize(
    ("listed", "verdict"),
    [
        (
            [{"id": "new", "isChecked": True, "checkedDateTime": "2026-12-03T08:30:15Z"}],
            'isChecked true, checkedDateTime "2026-12-03T08:30:15Z"',
        ),
        ([{"id": "new", "isChecked": False}], "isChecked false, checkedDateTime null"),
        ([{"id": "old", "isChecked": True}], "the new step is not in the collection"),
        (None, "rejected (404 ErrorItemNotFound)"),
    ],
)
def test_what_the_collection_shows_of_a_step_created_as_checked(listed, verdict):
    answer = refused(404, "ErrorItemNotFound") if listed is None else reply(200, {"value": listed})
    assert _checked(answer, reply(201, {"id": "new"})) == verdict


def ranged(**changes: object) -> dict:
    """DAILY with properties of its range changed or added."""
    return DAILY | {"range": DAILY["range"] | changes}


@pytest.mark.parametrize(
    ("returned", "differing"),
    [
        (DAILY, []),
        ({"range": DAILY["range"], "pattern": DAILY["pattern"]}, []),  # another order of keys
        (ranged(recurrenceTimeZone=None), []),  # null and absent are the same
        (
            ranged(startDate="2026-12-04"),
            ['recurrence.range.startDate (sent "2026-12-03", returned "2026-12-04")'],
        ),
        (
            ranged(recurrenceTimeZone="UTC", numberOfOccurrences=0),
            [
                'recurrence.range.recurrenceTimeZone (sent null, returned "UTC")',
                "recurrence.range.numberOfOccurrences (sent null, returned 0)",
            ],
        ),
        (
            DAILY | {"pattern": {"type": "daily", "daysOfWeek": ["monday"]}},
            [
                "recurrence.pattern.interval (sent 1, returned null)",
                'recurrence.pattern.daysOfWeek (sent null, returned ["monday"])',
            ],
        ),
        (None, [f"recurrence (sent {compact(DAILY)}, returned null)"]),
    ],
)
def test_where_a_returned_recurrence_differs_from_the_one_that_was_sent(returned, differing):
    assert _differing(DAILY, returned, "recurrence") == differing


# A recurrence as a GET returns it: with the defaults the service filled in.
FILLED = {
    "pattern": DAILY["pattern"] | {"month": 0, "daysOfWeek": [], "firstDayOfWeek": "sunday"},
    "range": DAILY["range"] | {"endDate": "0001-01-01", "recurrenceTimeZone": "UTC"},
}
READ = (200, TASK | {"recurrence": FILLED})
COPIED = (201, {"id": "copy", "recurrence": FILLED})
MOVED = FILLED | {"range": FILLED["range"] | {"startDate": "2026-12-04"}}
SAME = "accepted (201); recurrence of the new task equal to the one sent:"
START = 'recurrence.range.startDate (sent "2026-12-03", returned "2026-12-04")'
MISSING = (404, {"error": {"code": "ErrorItemNotFound", "message": "Gone."}})


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("answers", "verdict"),
    [
        ([(200, {"id": "one"})], "not sent: the GET returned recurrence null"),
        ([MISSING], "not sent: the GET rejected (404 ErrorItemNotFound)"),
        (
            [READ, (400, {"error": {"code": "InvalidRequest", "message": "Bad range."}})],
            "rejected (400 InvalidRequest: Bad range.)",
        ),
        ([READ, COPIED, COPIED], f"{SAME} yes"),
        (
            [READ, COPIED, (200, {"id": "copy", "recurrence": MOVED})],
            f"{SAME} NO, differing: {START}",
        ),
        # when the new task cannot be read, the answer to its creation is judged
        (
            [READ, (201, {"id": "copy", "recurrence": MOVED}), MISSING],
            f"{SAME} NO, differing: {START}",
        ),
    ],
)
async def test_the_round_trip_sends_the_recurrence_a_get_returned_and_compares(answers, verdict):
    sent: list[httpx.Request] = []
    left = iter(answers)

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        status, data = next(left)
        return httpx.Response(status, json=data)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url=BASE) as client:
        s = Session(client=client, out=lambda line: None, temp_id="list")
        due = s.at(s.today)
        assert await _round_trip(s, reply(201, {"id": "one"}), due) == verdict
    assert [request.method for request in sent] == ["GET", "POST", "GET"][: len(answers)]
    if len(sent) > 1:  # every property that came back is sent, the filled-in defaults too
        body = {"title": "recur round trip", "dueDateTime": due, "recurrence": FILLED}
        assert json.loads(sent[1].content) == body
