"""The live probe against the fake Graph service: a complete run, its report, its privacy."""

import copy
import platform
import re
from zoneinfo import ZoneInfo

import httpx
import live_probe
import pytest
from fake_graph import FakeGraph
from fake_helpers import (
    BASE,
    NOW,
    api_fixture,  # noqa: F401
    fake_fixture,  # noqa: F401
)
from probe_report import place, scrub, short_id

pytestmark = pytest.mark.anyio

ZONE = ZoneInfo("Asia/Shanghai")
TEMP_NAME = "mstodo-mcp probe 2026-12-03 16:30:15"  # NOW in ZONE
OWNED = ("PRIVATE-LIST-NAME", "PRIVATE-SHARED-LIST")
WRITTEN = '{"dateTime":"2026-12-03T00:00:00","timeZone":"China Standard Time"}'
STORED = '{"dateTime":"2026-12-02T16:00:00.0000000","timeZone":"UTC"}'
# What the report says when a step, an experiment or the reading of a collection went wrong.
TROUBLE = ("the probe failed here", "stopped early", "STOPPED EARLY", "skipped:")


def seed(fake: FakeGraph) -> list[str]:
    """Two lists of the account's owner, with tasks; returns every id that was created."""
    first = fake.add_list(OWNED[0], wellknown="defaultList")
    second = fake.add_list(OWNED[1], shared=True, owner=False)
    note = {"content": "PRIVATE-NOTE", "contentType": "text"}
    task = fake.add_task(first, "PRIVATE-TASK-TITLE", body=note, categories=["PRIVATE-CATEGORY"])
    step = fake.add_step(first, task, "PRIVATE-STEP")
    link = fake.add_link(first, task, url="https://example.com/PRIVATE-LINK", name="PRIVATE-LINK")
    other = fake.add_task(second, "PRIVATE-TASK-TITLE 2", status="completed")
    return [first, second, task, step, link, other]


def snapshot(fake: FakeGraph) -> list:
    """Everything the fake holds for the owner's two lists, to compare before and after."""
    lists = [fake.list_named(name) for name in OWNED]
    return copy.deepcopy([(item, fake.tasks_in(item["id"])) for item in lists])


async def list_names(fake: FakeGraph) -> list[str]:
    """The names of all lists the fake holds now."""
    headers = {"Authorization": f"Bearer {fake.get_token()}"}
    async with httpx.AsyncClient(transport=fake.transport, base_url=BASE, headers=headers) as api:
        lists = (await api.get("/me/todo/lists")).json()["value"]
    return sorted(item["displayName"] for item in lists)


async def run(api: httpx.AsyncClient) -> tuple[bool, str, list[float]]:
    """Run the probe; returns its result, its report and the waits it asked for."""
    lines: list[str] = []
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    ok = await live_probe.run_probe(api, ZONE, NOW, lines.append, sleep=sleep)
    return ok, "\n".join(lines), waits


async def test_a_full_run_completes_and_leaves_the_account_as_it_was(fake, api):
    seed(fake)
    before = snapshot(fake)
    ok, report, waits = await run(api)
    assert ok  # although the fake rejects several experiments
    assert "rejected (400 BadRequest)" in report
    assert [text for text in TROUBLE if text in report] == []  # and nothing else went wrong
    assert "Run completed: yes" in report
    assert "Temporary list deleted: yes" in report
    assert await list_names(fake) == sorted(OWNED)  # no probe list is left
    assert snapshot(fake) == before
    assert fake.peak_in_flight == 4  # the twelve creations of experiment B
    assert waits == []


async def test_every_write_targets_the_temp_list(fake, api):
    first, second, *_ = seed(fake)
    await run(api)
    writes = [record for record in fake.requests if record.method != "GET"]
    assert {record.method for record in writes} == {"POST", "PATCH", "DELETE"}
    creation, *others = writes
    assert (creation.method, creation.path) == ("POST", "/me/todo/lists")
    assert creation.json == {"displayName": TEMP_NAME}
    temp = others[-1].path  # the final DELETE is the one of the temp list
    assert others[-1].method == "DELETE" and re.fullmatch(r"/me/todo/lists/[^/]+", temp)
    assert all(record.path == temp or record.path.startswith(f"{temp}/") for record in others)
    assert len(others) > 60

    outside = [record for record in fake.requests if not record.path.startswith(temp)]
    assert {(record.method, place(record.path, {})) for record in outside} == {
        ("POST", "/me/todo/lists"),  # the creation of the temp list
        ("GET", "/me/todo/lists"),
        ("GET", "/me/todo/lists/delta"),
        ("GET", "/me/todo/lists/{list}/tasks"),  # L: a list id that does not exist
        ("GET", "/me/todo/lists/{list}/tasks/{task}"),  # L: through the default list
    }
    owned = [record for record in fake.requests if first in record.path or second in record.path]
    assert [(record.method, record.path.count("/")) for record in owned] == [("GET", 6)]
    assert second not in owned[0].path


async def test_the_report_has_a_header_a_section_per_experiment_and_a_summary(fake, api):
    seed(fake)
    _, report, _ = await run(api)
    header = report.split("\n\n")[0]
    for text in (
        "Local time: 2026-12-03 16:30:15 (UTC+0800)",
        "UTC time:   2026-12-03 08:30:15",
        "Asia/Shanghai (IANA name), China Standard Time (Windows name)",
        f"Python {platform.python_version()}, httpx {httpx.__version__}",
    ):
        assert text in header

    assert [letter for letter, _, _ in live_probe.EXPERIMENTS] == list("ABCDEFGHIJKLMN")
    titles = [f"== {letter}. {title} ==" for letter, title, _ in live_probe.EXPERIMENTS]
    positions = [report.index(title) for title in titles]
    assert positions == sorted(positions)
    body, summary = report.split("== Summary ==")
    assert len(body) > positions[-1]

    for letter, title, _ in live_probe.EXPERIMENTS:
        assert f"\n{letter}. {title}\n  => " in summary  # grouped by experiment letter
    concluded = [line for line in body.splitlines() if line.startswith("=> ")]
    assert [line[2:] for line in summary.splitlines() if line.startswith("  => ")] == concluded
    assert len(concluded) > 70
    assert "\nThrottled responses (429/503/504): 0\n" in summary
    assert summary.endswith("Run completed: yes\nTemporary list deleted: yes")


async def test_the_report_shows_each_request_with_its_answer(fake, api):
    seed(fake)
    _, report, _ = await run(api)
    assert (
        "POST /me/todo/lists/{list}/tasks\n"
        f'  body: {{"title":"due 1","dueDateTime":{WRITTEN}}}\n'
        f'  -> 201 {{"dueDateTime":{STORED}}}\n'
        "GET /me/todo/lists/{list}/tasks/{task}\n"
        f'  -> 200 {{"dueDateTime":{STORED}}}\n'
        "  = kept: the written instant\n"
    ) in report
    assert (
        "GET /me/todo/lists/{list}/tasks?$filter=status ne 'completed'\n"
        "  -> 200 10 item(s), nextLink: absent\n"
    ) in report
    assert (
        "GET /me/todo/lists/{list}/tasks/{task}\n"
        '  header Prefer: outlook.timezone="China Standard Time"\n'
        f'  -> 200 {{"dueDateTime":{STORED}}} [Preference-Applied: absent]\n'
    ) in report
    assert (
        'POST /me/todo/lists/{list}/tasks\n  body: {"title":""}\n'
        "  -> 400 BadRequest: Property 'title' must not be empty.\n"
    ) in report
    assert "GET /me/todo/lists/{task id, last 4 characters changed}" not in report
    assert "GET /me/todo/lists/{list}/tasks/{task id, last 4 characters changed}\n" in report
    assert "GET /me/todo/lists/{list id, last 4 characters changed}/tasks\n" in report
    assert "GET /me/todo/lists/{defaultList}/tasks/{task}\n" in report
    link = "https://graph.microsoft.com/v1.0/me/todo/lists/{list}/tasks?$skip=10"
    assert f"  nextLink: {link}\n" in report


async def test_the_conclusions_say_what_the_fake_does(fake, api):
    seed(fake)
    _, report, _ = await run(api)
    midnight = "stored value is the UTC instant of midnight in the written zone"
    gone = "404 ErrorItemNotFound"
    # Midnight UTC of D: where a completion is stamped, and a rule without a due date is due.
    stamp = '{"dateTime":"2026-12-03T00:00:00.0000000","timeZone":"UTC"}'
    monday = '{"dateTime":"2026-12-07T00:00:00.0000000","timeZone":"China Standard Time"}'
    for line in (
        "=> plain listing: 3 lists on 1 page(s); delta: 3 lists on 1 page(s); same ids: yes",
        "=> $top=100 on /me/todo/lists: rejected (400 BadRequest)",
        '=> 12 creations, 4 in flight: statuses {"201":12}; throttled responses: 0',
        "=> $top=5: 200, 5 items on the first page, nextLink present",
        "=> $filter=status eq 'completed': correct (2 of 2 expected tasks)",
        "=> $orderby=createdDateTime desc: rejected (400 BadRequest)",
        f"=> {midnight}: (1) yes, (3) yes, (4) yes, (5) yes",
        "=> a non-midnight time (15:30, user zone) is cut to midnight in the written zone",
        "=> IANA zone name on write: accepted, same stored value as with the Windows name",
        "=> time zone Not/AZone on write: rejected (400 BadRequest)",
        "=> PATCH reminderDateTime null: isReminderOn false, reminderDateTime null",
        "=> checklistItems inline on create: accepted (201); steps the task has afterwards: 2",
        '=> steps after the changes: ["s2","s3 renamed"]',
        f"=> recurrence without a due date: ACCEPTED; dueDateTime returned: {stamp}",
        "=> recurrence without range.startDate: rejected (400 invalidRequest)",
        f"=> weekly recurrence (D is a Thursday): accepted; dueDateTime returned: {monday}",
        f'=> PATCH completedDateTime null: 200; status "completed", completedDateTime {stamp}',
        "=> 300-character title with an emoji: 200; kept unchanged: yes (300 characters back)",
        f"=> a deleted task: DELETE 204; afterwards GET {gone}, PATCH {gone}, DELETE {gone}",
        "=> GET attachments of a task without any: 200, 0 items",
        "=> renaming a list: 200; name as written: yes",
        f"=> DELETE of a list that still contains tasks: 204; GET of the list afterwards: {gone}",
    ):
        assert line in report.splitlines()
    assert (  # created a day late, as real Graph has it without a zone, it moves on to D+2
        "=> completing a recurring task with PATCH: the original id stays open and a completed "
        'copy with a new id is added; its dueDateTime is now {"dateTime":"2026-12-04T16:00:00'
    ) in report
    assert (
        "=> PATCH status completed: completedDateTime is midnight UTC of the current UTC date = "
        "midnight UTC of the current local date (the same instant right now; they differ only "
        "between 00:00 and 08:00 local time); returned "
    ) in report


async def test_the_request_shapes_of_the_product_are_probed(fake, api):
    """Clearing a field, the completion date in a query, the paged read, what a copy sends."""
    seed(fake)
    _, report, _ = await run(api)
    opened = "/me/todo/lists/{list}/tasks?$filter=status ne 'completed'&$top=3"
    assert (  # ten open tasks: a nextLink that lost the page size would give 3 and 7 items
        f"GET {opened}\n"
        "  -> 200 3 item(s), nextLink: present\n"
        f"  nextLink: https://graph.microsoft.com/v1.0{opened}&$skip=3\n"
        f"  nextLink: https://graph.microsoft.com/v1.0{opened}&$skip=6\n"
        f"  nextLink: https://graph.microsoft.com/v1.0{opened}&$skip=9\n"
        "  followed to the end: statuses [200, 200, 200, 200], items per page [3, 3, 3, 1]\n"
    ) in report
    rule = (  # filled up, and from D+1: the task was created without a zone for its range
        '{"pattern":{"type":"daily","interval":1,"month":0,"dayOfMonth":0,"daysOfWeek":[],'
        '"firstDayOfWeek":"sunday","index":"first"},"range":{"type":"noEnd",'
        '"startDate":"2026-12-04","endDate":"0001-01-01","recurrenceTimeZone":"UTC",'
        '"numberOfOccurrences":0}}'
    )
    late = '{"dateTime":"2026-12-03T16:00:00.0000000","timeZone":"UTC"}'  # D+1
    assert (  # the round trip sends exactly the recurrence that the GET returned
        "GET /me/todo/lists/{list}/tasks/{task}\n"
        f'  -> 200 {{"recurrence":{rule},"dueDateTime":{late}}}\n'
        "POST /me/todo/lists/{list}/tasks\n"
        f'  body: {{"title":"recur round trip","dueDateTime":{WRITTEN},"recurrence":{rule}}}\n'
    ) in report

    since = "completedDateTime/dateTime ge '2026-12-02T00:00:00'"  # D-1
    conclusions = {
        f"$filter={since}": "rejected (400 BadRequest)",
        "$filter=completedDateTime/dateTime ge '2026-12-05T00:00:00'": "rejected (400 BadRequest)",
        f"$filter=status eq 'completed' and {since}": "correct (2 of 2 expected tasks)",
        "$orderby=completedDateTime/dateTime desc": "rejected (400 BadRequest)",
        "$filter=status ne 'completed'&$top=3, followed to the end": (
            "4 page(s) with 3, 3, 3, 1 item(s); exactly the 10 open tasks of the baseline: yes"
        ),
        "clearing a due date with PATCH null": "accepted (200); afterwards: dueDateTime gone",
        "clearing a note with empty text content": (
            'accepted (200); body afterwards: {"content":"","contentType":"text"}'
        ),
        "creating a step that is already checked": (
            "accepted (201); afterwards: isChecked true, "
            'checkedDateTime "2026-12-03T08:30:15.1234560Z"'
        ),
        "a recurrence as GET returns it, sent on create": (
            "accepted (201); recurrence of the new task equal to the one sent: NO, differing: "
            'recurrence.range.startDate (sent "2026-12-04", returned "2026-12-05")'
        ),
        "clearing the due date of a recurring task with PATCH null": (
            "accepted (200); afterwards: dueDateTime gone, recurrence gone"
        ),
        "clearing due date and recurrence in one request with PATCH null": (
            "accepted (200); afterwards: dueDateTime gone, recurrence gone"
        ),
        "clearing categories with an empty array": "accepted (200); categories afterwards: []",
    }
    for about, verdict in conclusions.items():
        assert f"=> {about}: {verdict}" in report.splitlines(), about


async def test_ids_are_shown_as_eight_characters_and_their_length(fake, api):
    seed(fake)
    _, report, _ = await run(api)
    temp_id = next(r.path for r in reversed(fake.requests) if r.method == "DELETE").split("/")[-1]
    assert short_id(temp_id) == f"{temp_id[:8]}…(120)"
    assert f'"id":"{short_id(temp_id)}"' in report
    assert temp_id not in report
    assert not re.search(r"[A-Za-z0-9_+=-]{40,}", report)  # no whole id anywhere


async def test_the_report_reveals_nothing_about_the_owners_data(fake, api):
    ids = seed(fake)
    _, report, _ = await run(api)
    assert "PRIVATE" not in report
    for secret in (*ids, fake.get_token()):
        assert secret not in report
    # what may be told about the owner's lists: counts and flags
    assert '=> lists: 3; wellknownListName {"defaultList":1,"none":2}; isShared: 1; ' in report


def test_scrub_removes_account_names_and_whole_ids():
    list_id = "AQMkADAwATM0MDAAMS0yMDkyLWVjMzYtMDACLTAwCgAuAAAD"
    context = (
        "https://graph.microsoft.com/v1.0/$metadata#users('someone%40outlook.com')"
        f"/todo/lists('{list_id}')/tasks/$entity"
    )
    text = scrub(f'{{"@odata.context":"{context}","mail":"some.one@example.org","x":"{"A" * 90}"}}')
    assert "someone" not in text and "some.one" not in text and "example.org" not in text
    assert "users('<user>')" in text and '"mail":"<email>"' in text
    assert list_id not in text and f"lists('AQMkADAw…({len(list_id)})')" in text
    assert '"x":"AAAAAAAA…(90)"' in text
    assert '{"@odata.context":"https://graph.microsoft.com/v1.0/$metadata#users' in text

    plain = "GET /me/todo/lists/{list}/tasks?$filter=status ne 'completed' (nextLink: absent)"
    assert scrub(plain) == plain


async def test_throttled_responses_are_retried_counted_and_listed(fake, api):
    seed(fake)
    fake.fail_next(429, retry_after=7, times=2)  # they hit the creation of the temp list
    ok, report, waits = await run(api)
    assert ok
    assert waits == [7, 7]
    retried = f'The creating request was retried. Should two lists named "{TEMP_NAME}" exist:'
    waited = "  (throttled: 429, Retry-After 7; waiting 7 s before retry 2 of 3)\n  -> 201 "
    assert retried in report and waited in report
    assert (
        "\nThrottled responses (429/503/504): 2\n  statuses: 429, 429; Retry-After values: 7, 7\n"
    ) in report.split("== Summary ==")[1]
    assert await list_names(fake) == sorted(OWNED)
