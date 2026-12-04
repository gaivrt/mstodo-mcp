"""create_tasks through the real server: many tasks in one call, every field read back.

How a task that repeats is sent is in test_server_create_repeat.py.
"""

import pytest
from fake_graph import FakeGraph
from server_harness import NOW, failed, handle_of, ok, seed, serve, ticking, wall

pytestmark = pytest.mark.anyio

DELTA = "/me/todo/lists/delta"
RENT = {
    "title": "Pay rent",
    "list": "Work",
    "note": "By bank transfer.\n\nBefore noon.",
    "due": "2026-12-10",
    "reminder": "2026-12-09 18:30",
    "importance": "high",
    "categories": ["Home", "Money"],
    "steps": ["Check the amount", "Send the transfer", "File the receipt"],
    "links": [{"url": "https://bank.example"}, {"url": "https://x.example/c", "name": "Contract"}],
    "repeat": "monthly",
}


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph(now=NOW)


@pytest.fixture
async def ids(fake):
    return await seed(fake)


@pytest.fixture
def server(fake, ids, tmp_path):
    return serve(fake, tmp_path, transport=ticking(fake))  # every request takes a second


def tasks_path(list_id: str) -> str:
    return f"/me/todo/lists/{list_id}/tasks"


def stored(fake: FakeGraph, list_id: str, title: str) -> dict:
    """The one task with this title that the fake holds in the list."""
    [task] = [task for task in fake.tasks_in(list_id) if task["title"] == title]
    return task


def utc(text: str) -> dict:
    return {"dateTime": f"{text}.0000000", "timeZone": "UTC"}


# --- where the tasks go ------------------------------------------------------------------


async def test_one_call_creates_tasks_in_several_lists(fake, ids, server):
    text = await ok(
        server,
        "create_tasks",
        list="work",
        tasks=[
            {"title": "Draft the budget"},  # names no list: the list of the call
            {"title": "Buy candles", "list": "groceries"},
            {"title": "File the tax return", "list": ids.default},
        ],
    )
    lines = text.splitlines()
    assert lines[:2] == ["Created 3 tasks.", ""]
    assert [line.split("  ", 1)[1] for line in lines[2:]] == [
        "Draft the budget  [Work]",
        "Buy candles  [🛒 Groceries]",
        "File the tax return  [Tasks]",
    ]
    assert stored(fake, ids.work, "Draft the budget")
    assert stored(fake, ids.groceries, "Buy candles")
    assert stored(fake, ids.default, "File the tax return")
    # The handles are the ones the read tools know these tasks by.
    handles = [line.split("  ")[0] for line in lines[2:]]
    assert handle_of(await ok(server, "find_tasks", list="work"), "Draft the budget") == handles[0]
    blocks = (await ok(server, "get_tasks", tasks=handles)).split("\n\n---\n\n")
    assert [block.splitlines()[0] for block in blocks] == [
        f"{handles[0]}  Draft the budget",
        f"{handles[1]}  Buy candles",
        f"{handles[2]}  File the tax return",
    ]


async def test_without_any_list_a_task_goes_to_the_default_list(fake, ids, server):
    text = await ok(server, "create_tasks", tasks=[{"title": "  Water the plants "}])
    summary, blank, line = text.splitlines()
    assert (summary, blank) == ("Created 1 task.", "")
    assert line.endswith("  Water the plants  [Tasks]")
    assert stored(fake, ids.default, "Water the plants")


async def test_a_call_whose_list_does_not_exist_creates_nothing(fake, ids, server):
    text = await failed(
        server, "create_tasks", list="Nowhere", tasks=[{"title": "A", "list": "Work"}]
    )
    assert text.endswith(
        'No list matches "Nowhere". Lists: Tasks, Work, 🛒 Groceries, Flagged Emails, Team board.'
    )
    assert [(sent.method, sent.path) for sent in fake.requests] == [("GET", DELTA)]


# --- what a task can be given ------------------------------------------------------------


async def test_every_field_of_a_new_task_reads_back_through_get_tasks(server):
    [line] = (await ok(server, "create_tasks", tasks=[RENT])).splitlines()[2:]
    handle = line.split("  ")[0]
    assert line == (
        f"{handle}  Pay rent  (due Thu 2026-12-10; high; repeats; reminder 2026-12-09 18:30; "
        "note; #Home; #Money)  [Work]  + 3 steps, 2 links"
    )
    assert (await ok(server, "get_tasks", tasks=[handle])).splitlines() == [
        f"{handle}  Pay rent",
        "List: Work",
        "Status: not started",
        "Due: Thu 2026-12-10",
        "Reminder: 2026-12-09 18:30",
        "Importance: high",
        "Repeats: every month on day 10",
        "Categories: Home, Money",
        "Created: 2026-12-04 11:00 · Modified: 2026-12-04 11:00",
        "Steps (0/3 done):",
        "  1. [ ] Check the amount",
        "  2. [ ] Send the transfer",
        "  3. [ ] File the receipt",
        "Links:",
        "  - https://bank.example",  # given without a name, stored under its url, shown once
        "  - Contract: https://x.example/c",
        "Note:",
        "By bank transfer.",
        "",
        "Before noon.",
    ]


async def test_the_answer_counts_steps_and_links_only_where_there_are_any(server):
    text = await ok(
        server,
        "create_tasks",
        tasks=[
            {"title": "One step", "steps": ["Pack"]},
            {"title": "One link", "links": [{"url": "https://x.example"}]},
            {"title": "Neither", "steps": [], "links": []},
        ],
    )
    assert [line.split("  ", 1)[1] for line in text.splitlines()[2:]] == [
        "One step  [Tasks]  + 1 step",
        "One link  [Tasks]  + 1 link",
        "Neither  [Tasks]",
    ]


@pytest.mark.parametrize(
    ("zone", "today", "midnight_today", "midnight_on_the_10th"),
    [
        ("Asia/Shanghai", "Fri 2026-12-04", "2026-12-03T16:00:00", "2026-12-09T16:00:00"),
        ("America/New_York", "Thu 2026-12-03", "2026-12-03T05:00:00", "2026-12-10T05:00:00"),
    ],
)
async def test_a_due_date_is_stored_as_local_midnight_in_the_zone_of_the_server(
    fake, ids, tmp_path, zone, today, midnight_today, midnight_on_the_10th
):
    server = serve(fake, tmp_path, timezone=zone)
    text = await ok(
        server,
        "create_tasks",
        tasks=[{"title": "Pay rent", "due": "2026-12-10"}, {"title": "Call back", "due": "today"}],
    )
    assert stored(fake, ids.default, "Pay rent")["dueDateTime"] == utc(midnight_on_the_10th)
    assert stored(fake, ids.default, "Call back")["dueDateTime"] == utc(midnight_today)
    assert "  Pay rent  (due Thu 2026-12-10)  [Tasks]" in text
    assert f"  Call back  (due {today}, today)  [Tasks]" in text


async def test_a_reminder_is_stored_as_that_moment_and_switched_on(fake, ids, server):
    text = await ok(
        server,
        "create_tasks",
        tasks=[{"title": "Call the bank", "reminder": "tomorrow 09:00"}, {"title": "No reminder"}],
    )
    reminded = stored(fake, ids.default, "Call the bank")
    assert reminded["isReminderOn"] is True
    assert reminded["reminderDateTime"] == utc("2026-12-05T01:00:00")  # 09:00 in Shanghai
    assert "  Call the bank  (reminder 2026-12-05 09:00)  [Tasks]" in text
    quiet = stored(fake, ids.default, "No reminder")
    assert quiet["isReminderOn"] is False and "reminderDateTime" not in quiet


# --- what is sent ------------------------------------------------------------------------


async def test_one_enumeration_then_every_task_followed_by_its_steps_and_nothing_else(
    fake, ids, server
):
    link = {"url": "https://x.example/c", "name": "Contract"}
    await ok(
        server,
        "create_tasks",
        list="Work",
        tasks=[
            {"title": "A", "steps": ["a1", "a2"]},
            {"title": "B", "list": "groceries", "due": "tomorrow"},
            {"title": "C", "steps": ["c1"], "links": [link]},
        ],
    )
    work = tasks_path(ids.work)
    a, c = stored(fake, ids.work, "A")["id"], stored(fake, ids.work, "C")["id"]
    assert [(sent.method, sent.path, sent.json) for sent in fake.requests] == [
        ("GET", DELTA, None),
        ("POST", work, {"title": "A"}),
        ("POST", f"{work}/{a}/checklistItems", {"displayName": "a1"}),
        ("POST", f"{work}/{a}/checklistItems", {"displayName": "a2"}),
        ("POST", tasks_path(ids.groceries), {"title": "B", "dueDateTime": wall("2026-12-05")}),
        (
            "POST",
            work,
            {
                "title": "C",
                "linkedResources": [
                    {
                        "webUrl": "https://x.example/c",
                        "displayName": "Contract",
                        "applicationName": "mstodo-mcp",
                    }
                ],
            },
        ),
        ("POST", f"{work}/{c}/checklistItems", {"displayName": "c1"}),
    ]


@pytest.mark.parametrize(
    ("tasks", "said"),
    [
        ([], "at least 1 item"),
        ([{"title": "T"}] * 51, "at most 50 items"),
        ([{"title": "T", "priority": "high"}], "tasks.0.priority\n  Extra inputs are not"),
        ([{"note": "A task without a title"}], "tasks.0.title\n  Field required"),
        ([{"title": "T", "importance": "urgent"}], "'low', 'normal' or 'high'"),
        ([{"title": "T", "steps": "Pack"}], "tasks.0.steps\n  Input should be"),
        ([{"title": "T", "links": [{"href": "https://x.example"}]}], "tasks.0.links.0.url\n"),
        ([{"title": "T", "categories": [1]}], "tasks.0.categories.0\n  Input should be"),
    ],
)
async def test_a_call_of_the_wrong_shape_fails_as_a_whole_and_sends_nothing(
    fake, server, tasks, said
):
    assert said in await failed(server, "create_tasks", tasks=tasks)
    assert fake.requests == []
