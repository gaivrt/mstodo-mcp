"""Steps of the follow-up run on scripted answers: what the fake cannot be made to show.

Every test hands one step the answers of a service in the order the step asks for them,
mostly as the first live run showed them, and checks which requests the step sent and what
it concluded from the answers.
"""

import contextlib
import json
from collections.abc import AsyncIterator
from zoneinfo import ZoneInfo

import httpx
import pytest
from fake_helpers import BASE, NOW
from probe_exp_content import LINK
from probe_exp_repeat import case
from probe_exp_repeat_changes import completing, copied, kept, preferring
from probe_exp_repeat_rules import Found
from probe_exp_repeat_steps import expanded, expanding, inline_steps, steps_told
from probe_http import Session
from probe_report import compact
from test_live_probe_repeat_verdicts import (
    LOS_ANGELES,
    PACIFIC,
    SENT,
    WINDOWS,
    D,
    at,
    copy,
    ranged,
    reply,
    step,
    task,
)

pytestmark = pytest.mark.anyio

Script = AsyncIterator[tuple[Session, list[httpx.Request], list[str]]]
RULE = {
    "pattern": {"type": "daily", "interval": 1},
    "range": {"type": "noEnd", "startDate": "2026-12-03"},
}
NO = (400, {"error": {"code": "invalidRequest", "message": "Invalid request"}})
WHY = "rejected (400 invalidRequest: Invalid request)"
GONE = (404, {"error": {"code": "ErrorItemNotFound", "message": "Gone."}})
# The first live run, moved to this D: the POST answers in the user's zone, a GET in UTC.
LATE = task(at("2026-12-04T00:00:00.0000000", WINDOWS), "2026-12-04", WINDOWS, id="one")
KEPT_LATE = task(at("2026-12-03T16:00:00.0000000"), "2026-12-04", id="one")
ON_D = task(at("2026-12-02T16:00:00.0000000"), id="one")
A_WEEK_ON = task(at("2026-12-09T16:00:00.0000000"), "2026-12-10", id="one")


@contextlib.asynccontextmanager
async def scripted(answers: list[tuple[int, object]]) -> Script:
    """A session in Shanghai whose requests are answered from a script, in the order sent."""
    sent: list[httpx.Request] = []
    lines: list[str] = []
    left = iter(answers)

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        status, data = next(left)
        return httpx.Response(status, json=data)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url=BASE) as client:
        zone = ZoneInfo("Asia/Shanghai")
        yield (
            Session(client=client, out=lines.append, zone=zone, now=NOW, temp_id="list"),
            sent,
            lines,
        )


def shown(sent: list[httpx.Request]) -> list[str]:
    """The requests as 'METHOD tasks/...': their paths from the temp list's tasks on."""
    root = f"{httpx.URL(BASE).path}/me/todo/lists/list/"
    return [f"{request.method} {request.url.path.removeprefix(root)}" for request in sent]


def concluded(s: Session) -> list[str]:
    return [text for _, text in s.conclusions]


@pytest.mark.parametrize(
    ("answers", "verdict"),
    [
        ([(201, LATE), (200, KEPT_LATE)], "1 day(s) late"),
        ([(201, ON_D), (200, ON_D)], "as asked"),
        ([NO], "rejected (400 invalidRequest)"),
        ([(201, ON_D), (200, A_WEEK_ON)], "7 day(s) late (the POST answered: as asked)"),
        ([(201, LATE), (200, ON_D)], "as asked (the POST answered: 1 day(s) late)"),
        (
            [(201, ON_D), GONE],
            "as asked (by the POST answer: the GET was rejected, 404 ErrorItemNotFound)",
        ),
        ([(201, {"id": "one"}), (200, {"id": "one"})], "no due date"),
        ([(201, {"title": "repeat daily a"})], "no id came back"),
    ],
)
async def test_a_case_posts_the_task_reads_it_back_and_takes_the_verdict_of_the_get(
    answers, verdict
):
    async with scripted(answers) as (s, sent, _):
        due = s.at(D)
        told, created = await case(s, "repeat daily a", due, RULE, D)
    assert told == verdict and created.status == answers[0][0]
    assert shown(sent) == ["POST tasks", "GET tasks/one"][: len(answers)]  # no GET of no task
    body = {"title": "repeat daily a", "dueDateTime": due, "recurrence": RULE}
    assert json.loads(sent[0].content) == body
    assert ";" not in told  # the verdicts of a rule are listed with semicolons between them


async def test_a_case_says_for_both_answers_the_date_next_to_d_and_the_range_they_hold():
    async with scripted([(201, LATE), (200, KEPT_LATE)]) as (s, _, lines):
        await case(s, "repeat daily a", s.at(D), RULE, D)
    got = "asked Thu 2026-12-03, got Fri 2026-12-04: 1 day(s) late; startDate 2026-12-04 (D+1)"
    assert [line for line in lines if line.startswith("  = ")] == [
        f'  = POST: {got}, recurrenceTimeZone "China Standard Time"',
        f'  = GET: {got}, recurrenceTimeZone "UTC"',
    ]


async def test_a_case_without_a_due_date_sends_none_and_is_still_judged_against_d():
    utc_midnight = task(at("2026-12-03T00:00:00.0000000"), id="one")  # I(2) of the first live run
    async with scripted([(201, utc_midnight), (200, utc_midnight)]) as (s, sent, _):
        told, _ = await case(s, "repeat daily e", None, RULE, D)
    assert json.loads(sent[0].content) == {"title": "repeat daily e", "recurrence": RULE}
    assert told == "as asked, at 08:00 instead of midnight"


async def test_a_case_written_west_of_utc_is_judged_as_a_date_there():
    early = task(at("2026-12-02T00:00:00.0000000", PACIFIC), "2026-12-02", PACIFIC, id="one")
    kept_early = task(at("2026-12-02T08:00:00.0000000"), "2026-12-02", id="one")
    async with scripted([(201, early), (200, kept_early)]) as (s, sent, lines):
        due = s.at(D, zone=PACIFIC)
        told, _ = await case(s, "repeat west a", due, RULE, D, LOS_ANGELES)
    assert told == "1 day(s) early"
    assert json.loads(sent[0].content)["dueDateTime"] == at("2026-12-03T00:00:00", PACIFIC)
    got = "asked Thu 2026-12-03, got Wed 2026-12-02: 1 day(s) early; startDate 2026-12-02 (D-1)"
    assert lines[-2:] == [
        f'  = POST: {got}, recurrenceTimeZone "Pacific Standard Time"',
        f'  = GET: {got}, recurrenceTimeZone "UTC"',
    ]


COMPLETING = "completing a daily task due D with PATCH status completed"
DAILY_ON_D = {"dueDateTime": at("2026-12-03T00:00:00", WINDOWS), "recurrence": RULE}
DONE = {"$filter": "status eq 'completed'"}
NEXT = task(at("2026-12-03T16:00:00.0000000"), id="one", status="notStarted")
NONE_YET = (200, {"value": [NEXT | {"status": "completed"}]})  # only the task itself, no copy


@pytest.mark.parametrize(
    ("listings", "waits"),
    [
        ([(200, {"value": [copy()]})], []),
        ([NONE_YET, (200, {"value": [copy()]})], [5]),  # the copy shows up late: a second look
        ([(200, {"value": []}), (200, {"value": []})], [5]),  # and no third one
        ([NO], []),
    ],
)
async def test_completing_reads_the_task_and_looks_for_its_completed_copy(listings, waits):
    asked: list[float] = []

    async def sleep(seconds: float) -> None:
        asked.append(seconds)

    async with scripted([(201, ON_D), (200, NEXT), (200, NEXT), *listings]) as (s, sent, _):
        s.sleep = sleep
        await completing(s, DAILY_ON_D)
        left = copied(reply(*listings[-1]), "one", s)
        told = [
            f"{COMPLETING}: accepted (200); {kept(reply(200, NEXT), s)}",
            f"the completed copy that this left in the list: {left}",
        ]
    assert asked == waits
    assert shown(sent) == [
        "POST tasks",
        "PATCH tasks/one",
        "GET tasks/one",
        *["GET tasks"] * len(listings),
    ]
    assert json.loads(sent[0].content) == {"title": "patch 7"} | DAILY_ON_D
    assert json.loads(sent[1].content) == {"status": "completed"}
    assert [dict(request.url.params) for request in sent[2:]] == [{}, *[DONE] * len(listings)]
    assert concluded(s) == told


@pytest.mark.parametrize(
    ("answers", "told"),
    [
        ([(201, ON_D), NO], f"{COMPLETING}: {WHY}"),
        ([NO], f"{COMPLETING}: not run, the task for it was not created: {WHY}"),
        (
            [(201, {"title": "patch 7"})],
            f"{COMPLETING}: not run, the task for it was not created: no id came back",
        ),
    ],
)
async def test_a_completion_that_is_rejected_is_reported_and_nothing_is_read(answers, told):
    async with scripted(answers) as (s, sent, _):
        await completing(s, DAILY_ON_D)
    assert shown(sent) == ["POST tasks", "PATCH tasks/one"][: len(answers)]
    assert concluded(s) == [told]


PREFER = 'a repeating task read with Prefer: outlook.timezone="China Standard Time"'


@pytest.mark.parametrize(
    ("found", "target"),
    [
        (Found(made={("daily", "b"): reply(201, {"id": "zoned"})}), "zoned"),
        (
            Found(
                made={("daily", "a"): reply(201, {"id": "plain"}), ("daily", "b"): reply(*NO)},
                b_rejected=True,
            ),
            "plain",
        ),
    ],
)
async def test_the_prefer_read_is_a_get_of_part_1s_daily_task_with_the_header(found, target):
    local = task(at("2026-12-04T00:00:00.0000000", WINDOWS), "2026-12-04", id=target)
    async with scripted([(200, local)]) as (s, sent, _):
        await preferring(s, found)
    assert shown(sent) == [f"GET tasks/{target}"]
    assert sent[0].headers["Prefer"] == 'outlook.timezone="China Standard Time"'
    assert concluded(s) == [
        f"{PREFER}: dueDateTime {compact(local['dueDateTime'])} (next to D: 1 day(s) late); "
        f"recurrence.range {compact(ranged('2026-12-04'))}"
    ]


async def test_without_a_task_of_part_1_the_prefer_read_is_not_sent_and_a_rejection_is_told():
    async with scripted([NO]) as (s, sent, _):
        await preferring(s, Found(made={("daily", "b"): reply(*NO)}))
        await preferring(s, Found(b_rejected=True))
        assert sent == []
        await preferring(s, Found(made={("daily", "b"): reply(201, {"id": "zoned"})}))
    assert concluded(s) == [
        f"{PREFER}: not run, part 1 left no daily task in shape b",
        f"{PREFER}: not run, part 1 left no daily task in shape a",
        f"{PREFER}: {WHY}",
    ]


INLINE = "five checklistItems (the third with isChecked true) and one linkedResources entry inline"
EXPANDS = ("checklistItems", "checklistItems,linkedResources", "attachments")
STEPS = [
    {"displayName": "s1"},
    {"displayName": "s2"},
    {"displayName": "s3", "isChecked": True},
    {"displayName": "s4"},
    {"displayName": "s5"},
]


async def test_parts_4_and_5_read_the_task_that_was_created_with_its_steps_inline():
    found = Found()
    listed = [step(name, checked=name == "s3") for name in SENT]
    first = {"id": "one", "checklistItems": listed}
    second = {"id": "one", "checklistItems": listed[::-1], "linkedResources": [LINK]}
    answers = [(201, {"id": "one"}), (200, {"value": listed}), (200, first), (200, second), NO]
    async with scripted(answers) as (s, sent, _):
        await inline_steps(s, found)
        await expanding(s, found)
    assert shown(sent) == ["POST tasks", "GET tasks/one/checklistItems", *["GET tasks/one"] * 3]
    body = {"title": "inline five", "checklistItems": STEPS, "linkedResources": [LINK]}
    assert json.loads(sent[0].content) == body
    queries = [{}, *({"$expand": kinds} for kinds in EXPANDS)]
    assert [dict(request.url.params) for request in sent[1:]] == queries
    assert concluded(s) == [
        f"{INLINE} on create: accepted (201)",
        *steps_told(listed),
        "$expand=checklistItems on a single task: accepted (200); "
        f"{expanded(reply(200, first), SENT)}",
        "$expand=checklistItems,linkedResources on a single task: accepted (200); "
        f"{expanded(reply(200, second), SENT)}",
        f"$expand=attachments on a single task: {WHY}",
    ]


async def test_rejected_with_the_link_the_steps_are_given_inline_once_more_without_it():
    found = Found()
    listed = [step(name) for name in SENT]
    async with scripted([NO, (201, {"id": "two"}), (200, {"value": listed})]) as (s, sent, _):
        await inline_steps(s, found)
    assert shown(sent) == ["POST tasks", "POST tasks", "GET tasks/two/checklistItems"]
    again = {"title": "inline five, no link", "checklistItems": STEPS}
    assert json.loads(sent[1].content) == again
    assert found.steps.id == "two"  # the task part 5 reads
    assert concluded(s) == [
        f"{INLINE} on create: {WHY}",
        "the same five checklistItems inline, without the link, on create: accepted (201)",
        *steps_told(listed),
    ]


async def test_without_a_task_from_part_4_part_5_makes_one_with_two_steps_and_a_link():
    found = Found()
    read = {"id": "own", "checklistItems": [step("s1"), step("s2")], "linkedResources": [LINK]}
    made = [(201, {"id": name}) for name in ("own", "step 1", "step 2", "link")]
    async with scripted([NO, NO, *made, (200, read), (200, read), NO]) as (s, sent, _):
        await inline_steps(s, found)
        assert found.steps is None
        await expanding(s, found)
    assert shown(sent) == [
        *["POST tasks"] * 3,
        *["POST tasks/own/checklistItems"] * 2,
        "POST tasks/own/linkedResources",
        *["GET tasks/own"] * 3,
    ]
    bodies = [{"title": "expand stand-in"}, {"displayName": "s1"}, {"displayName": "s2"}, LINK]
    assert [json.loads(request.content) for request in sent[2:6]] == bodies
    assert [dict(request.url.params) for request in sent[6:]] == [
        {"$expand": kinds} for kinds in EXPANDS
    ]
    told = (
        'accepted (200); checklistItems 2 item(s), returned as ["s1","s2"] (the order sent); '
        "linkedResources 1 item(s); attachments absent"
    )
    assert concluded(s)[2:] == [
        "the task read in this part: made here with 2 steps and 1 link (part 4 left none)",
        f"$expand=checklistItems on a single task: {told}",
        f"$expand=checklistItems,linkedResources on a single task: {told}",
        f"$expand=attachments on a single task: {WHY}",
    ]


async def test_when_part_5_cannot_make_its_own_task_either_it_says_so_and_reads_nothing():
    async with scripted([NO]) as (s, sent, _):
        await expanding(s, Found())
    assert shown(sent) == ["POST tasks"]
    assert concluded(s) == [f"$expand on a single task: not run, {WHY}"]
