"""move_tasks: a task is copied to the other list, checked against the original, which then goes."""

import pytest
from fake_graph import FakeGraph
from mcp.server.mcpserver import MCPServer
from move_helpers import DELTA, bodies, essence, handles, line_of, sent, task_path, titled
from repeat_helpers import weekly
from server_harness import (
    NOW,
    at,
    failed,
    graph_request,
    ok,
    one_at_a_time,
    repeating,
    seed,
    serve,
    wall,
)

pytestmark = pytest.mark.anyio

UNKNOWN = "{0}: Unknown task '{0}'. Run find_tasks to look it up first."
GONE = (
    "{0}: This task no longer exists (deleted or moved in another app?). "
    "Run find_tasks to look it up again."
)
ALREADY = "nothing was sent: the task is in this list already"
NO_RULE = "the repetition this completed task still carried was not copied"


@pytest.fixture(name="fake")
def fake_fixture() -> FakeGraph:
    return FakeGraph(now=NOW)


@pytest.fixture(name="ids")
async def ids_fixture(fake):
    return await seed(fake)


@pytest.fixture(name="server")
def server_fixture(fake, ids, tmp_path, monkeypatch) -> MCPServer:
    one_at_a_time(monkeypatch)  # so that the requests of a move come in an order to count on
    return serve(fake, tmp_path)


async def moved(fake, server, ids, title: str, source: str = "default", view: str = "open") -> str:
    """Move the one task titled ``title`` to Work, which has to work; the id of its copy.

    Checked on the way: the answer is the line find_tasks shows for the task afterwards, under
    the handle it had; the task is gone from its list; and the copy is what the task was.
    """
    [task_id] = titled(fake, getattr(ids, source), title)
    before = essence(fake, task_id)
    [handle] = await handles(server, title, view=view, list=getattr(ids, source))
    fake.requests.clear()
    text = await ok(server, "move_tasks", tasks=[handle], to_list="Work")
    requests = list(fake.requests)
    line = await line_of(server, title, view)
    assert line.startswith(f"{handle}  {title}  ") and line.endswith("  [Work]")
    summary, blank, shown = text.split("\n")
    assert (summary, blank) == ("Moved 1 task.", "")
    assert shown == line or shown.startswith(f"{line}  + ")
    assert titled(fake, getattr(ids, source), title) == []
    [copy_id] = titled(fake, ids.work, title)
    assert essence(fake, copy_id) == before
    fake.requests[:] = requests  # what the move sent, for the test to look at
    return copy_id


async def test_a_plain_task_is_copied_checked_and_deleted(fake, ids, server):
    plain = fake.add_task(ids.default, "Plain")
    copy = await moved(fake, server, ids, "Plain")
    source, target = task_path(ids.default, plain), task_path(ids.work, copy)
    assert sent(fake) == [
        ("GET", DELTA),
        ("GET", source),
        ("GET", f"{source}/checklistItems"),
        ("GET", f"{source}/linkedResources"),
        ("POST", f"/me/todo/lists/{ids.work}/tasks"),
        ("GET", target),
        ("GET", f"{target}/checklistItems"),
        ("GET", f"{target}/linkedResources"),
        ("DELETE", source),
    ]
    assert bodies(fake) == [{"title": "Plain"}]
    with pytest.raises(KeyError):
        fake.task(plain)


async def test_everything_a_task_carries_goes_along(fake, ids, server):
    fake.add_task(
        ids.default,
        "Plan the quarter",
        body={"content": "a note\nof two lines", "contentType": "text"},
        importance="high",
        categories=["Red", "Blue"],
        status="inProgress",
        dueDateTime=wall("2026-12-07"),
        startDateTime=wall("2026-12-05"),
        reminderDateTime=wall("2026-12-06T09:30:00"),
        isReminderOn=True,
    )
    await moved(fake, server, ids, "Plan the quarter")
    assert bodies(fake) == [
        {
            "title": "Plan the quarter",
            "body": {"content": "a note\nof two lines", "contentType": "text"},
            "importance": "high",
            "categories": ["Red", "Blue"],
            "status": "inProgress",
            "dueDateTime": wall("2026-12-07T00:00:00"),
            "startDateTime": wall("2026-12-05T00:00:00"),
            "reminderDateTime": wall("2026-12-06T09:30:00"),  # as create_tasks writes one
            "isReminderOn": True,
        }
    ]


async def test_a_reminder_that_is_off_moves_without_the_time_left_on_it(fake, ids, server):
    """Graph keeps the switch on while there is a time: off with a time is not asked of it."""
    task = fake.add_task(ids.default, "Muted", reminderDateTime=wall("2026-12-06T09:30:00"))
    fake.task(task)["isReminderOn"] = False  # as another app may have left it
    [handle] = await handles(server, "Muted")
    fake.requests.clear()
    text = await ok(server, "move_tasks", tasks=[handle], to_list="Work")
    assert text == f"Moved 1 task.\n\n{await line_of(server, 'Muted')}"
    assert bodies(fake) == [{"title": "Muted"}]
    assert not any("isReminderOn" in request.json for request in fake.requests if request.json)
    [copy] = titled(fake, ids.work, "Muted")
    assert fake.task(copy)["isReminderOn"] is False and "reminderDateTime" not in fake.task(copy)
    assert titled(fake, ids.default, "Muted") == []
    assert ("DELETE", task_path(ids.default, task)) in sent(fake)


async def test_steps_and_links_go_along_in_their_order(fake, ids, server):
    """The steps were made in one instant: nothing but the order Graph gives tells them apart."""
    task = fake.add_task(ids.default, "Pack")
    for name, checked in (("Tent", False), ("Stove", True), ("Map", False), ("Boots", True)):
        fake.add_step(ids.default, task, name, checked=checked)
    fake.add_link(ids.default, task, url="https://example.com/list", name="List", app="Browser")
    path = f"{task_path(ids.default, task)}/linkedResources"
    ticket = {"webUrl": "https://example.com/t/7", "displayName": "T-7", "externalId": "t-7"}
    await graph_request(fake, "POST", path, ticket)
    fake.add_link(ids.default, task, url="https://example.com/bare")
    fake.requests.clear()

    copy = await moved(fake, server, ids, "Pack")
    target = task_path(ids.work, copy)
    assert sent(fake)[4:9] == [
        ("POST", f"/me/todo/lists/{ids.work}/tasks"),
        *[("POST", f"{target}/checklistItems")] * 4,
    ]
    assert bodies(fake) == [
        {
            "title": "Pack",
            "linkedResources": [
                {
                    "webUrl": "https://example.com/list",
                    "displayName": "List",
                    "applicationName": "Browser",
                },
                ticket,
                {"webUrl": "https://example.com/bare"},
            ],
        },
        {"displayName": "Tent", "isChecked": False},
        {"displayName": "Stove", "isChecked": True},
        {"displayName": "Map", "isChecked": False},
        {"displayName": "Boots", "isChecked": True},
    ]
    [handle] = await handles(server, "Pack")
    shown = await ok(server, "get_tasks", tasks=[handle])
    assert "Steps (2/4 done):\n  1. [ ] Tent\n  2. [x] Stove\n  3. [ ] Map\n  4. [x] Boots" in shown
    assert "  - List: https://example.com/list\n  - T-7: https://example.com/t/7" in shown


async def test_a_completed_task_keeps_the_day_it_was_completed_on(fake, ids, server):
    copy = await moved(fake, server, ids, "Book flights", view="completed")
    assert bodies(fake) == [
        {
            "title": "Book flights",
            "status": "completed",
            "completedDateTime": wall("2026-12-03T00:00:00"),
        }
    ]
    assert fake.task(copy)["completedDateTime"] == {
        "dateTime": "2026-12-02T16:00:00.0000000",  # midnight of the 3rd in Shanghai
        "timeZone": "UTC",
    }


async def test_a_task_completed_after_midnight_keeps_the_day_it_shows(fake, ids, server):
    """Done at 01:00 on the 4th in Shanghai: Graph stamps the 3rd, the day it was in UTC."""
    fake.add_task(ids.default, "Night shift", dueDateTime=wall("2026-12-03"))
    [handle] = await handles(server, "Night shift")
    fake.now = at("2026-12-04 01:00")
    await ok(server, "complete_tasks", tasks=[handle])
    fake.now = NOW
    [task] = titled(fake, ids.default, "Night shift")
    assert fake.task(task)["completedDateTime"]["dateTime"] == "2026-12-03T00:00:00.0000000"
    assert "completed 2026-12-04" in await line_of(server, "Night shift", "completed", "Tasks")

    await moved(fake, server, ids, "Night shift", view="completed")
    [copy] = bodies(fake)
    assert copy["completedDateTime"] == wall("2026-12-04T00:00:00")
    assert copy["dueDateTime"] == wall("2026-12-03T00:00:00")
    assert "completed 2026-12-04" in await line_of(server, "Night shift", "completed")


async def test_what_a_repeating_task_left_completed_moves_without_its_rule(fake, ids, server):
    [handle] = await handles(server, "Order veg box")
    await ok(server, "complete_tasks", tasks=[handle])
    [done] = [task for task in fake.tasks_in(ids.groceries) if task["status"] == "completed"]
    assert done["recurrence"]["pattern"]["type"] == "weekly"  # Graph leaves it on the copy
    [handle] = await handles(server, "Order veg box", view="completed")
    fake.requests.clear()

    text = await ok(server, "move_tasks", tasks=[handle], to_list="Work")
    line = await line_of(server, "Order veg box", "completed")
    assert text == f"Moved 1 task.\n\n{line}  + {NO_RULE}"
    assert line.startswith(f"{handle}  Order veg box  ") and line.endswith("  [Work]")
    assert bodies(fake) == [
        {
            "title": "Order veg box",
            "status": "completed",
            "completedDateTime": wall("2026-12-04T00:00:00"),
            "dueDateTime": wall("2026-12-04T00:00:00"),
        }
    ]
    [copy] = fake.tasks_in(ids.work)[-1:]
    assert (copy["title"], copy["status"], "recurrence" in copy) == (
        "Order veg box",
        "completed",
        False,
    )
    assert [task["status"] for task in fake.tasks_in(ids.groceries)] == ["notStarted"] * 2


RULES = [
    repeating("2026-12-04"),
    repeating("2026-12-04", interval=3),
    weekly("2026-12-02", "monday", "wednesday"),
    weekly("2026-12-04", "friday"),
    weekly("2026-12-05", "tuesday", "saturday", interval=2),
    repeating("2026-12-05", "weekly", daysOfWeek=["saturday"], firstDayOfWeek="monday"),
    repeating("2026-12-04", "absoluteMonthly", dayOfMonth=4),
    repeating("2026-12-31", "absoluteMonthly", interval=2, dayOfMonth=31),
    repeating("2026-12-04", "absoluteYearly", dayOfMonth=4, month=12),
]


@pytest.mark.parametrize("rule", RULES, ids=lambda rule: str(rule["recurrence"]["pattern"]))
async def test_a_repeating_task_keeps_its_rule_and_its_due_date(fake, ids, server, rule):
    """The copy is written as create_tasks writes that due date with that rule, and no other way."""
    twin = fake.add_task(ids.groceries, "Water the plants", **rule)
    fake.add_task(ids.default, "Water the plants", **rule)
    copy = await moved(fake, server, ids, "Water the plants")
    assert bodies(fake) == [{"title": "Water the plants", **rule}]

    # Completed, the copy moves on to the day the task would have moved on to in its old list.
    lines = (await ok(server, "find_tasks", query="Water the plants")).split("\n\n")[1]
    both = [line.split("  ")[0] for line in lines.splitlines()]
    assert len(both) == 2
    await ok(server, "complete_tasks", tasks=both)
    after = essence(fake, copy)
    assert after == essence(fake, twin)
    assert after["due"] > NOW.date() and after["status"] == "notStarted"


@pytest.mark.parametrize("status", ["notStarted", "inProgress", "waitingOnOthers", "deferred"])
async def test_a_task_moves_in_whatever_status_it_is(fake, ids, server, status):
    fake.add_task(ids.default, "Wait for the plumber", status=status)
    copy = await moved(fake, server, ids, "Wait for the plumber")
    said = {} if status == "notStarted" else {"status": status}
    assert bodies(fake) == [{"title": "Wait for the plumber"} | said]
    assert fake.task(copy)["status"] == status


async def test_a_task_of_a_shared_list_moves_like_any_other(fake, ids, server):
    await moved(fake, server, ids, "Review roadmap with Dana", source="team")
    [handle] = await handles(server, "Buy oat milk")
    text = await ok(server, "move_tasks", tasks=[handle], to_list="team board")
    assert text == f"Moved 1 task.\n\n{await line_of(server, 'Buy oat milk', list='Team board')}"
    assert titled(fake, ids.groceries, "Buy oat milk") == []
    assert len(titled(fake, ids.team, "Buy oat milk")) == 1


async def test_the_handle_goes_with_the_task(fake, ids, server):
    """What the agent held before the move names the task in its new list afterwards."""
    [handle] = await handles(server, "Call dentist")
    await ok(server, "move_tasks", tasks=[handle], to_list="Work")
    [copy] = titled(fake, ids.work, "Call dentist")
    assert copy != ids.dentist

    shown = await ok(server, "get_tasks", tasks=[handle])
    assert shown.startswith(f"{handle}  Call dentist\nList: Work\n")
    assert await handles(server, "Call dentist", list="Work") == [handle]  # and no second one
    assert "Call dentist" not in await ok(server, "find_tasks", list="Tasks")
    await ok(server, "update_tasks", updates=[{"task": handle, "title": "Call the dentist"}])
    assert fake.task(copy)["title"] == "Call the dentist"
    await ok(server, "complete_tasks", tasks=[handle])
    assert fake.task(copy)["status"] == "completed"
    back = await ok(server, "move_tasks", tasks=[handle], to_list="Tasks")
    assert back.startswith("Moved 1 task.\n\n" + handle + "  Call the dentist  ")
    assert titled(fake, ids.work, "Call the dentist") == []


async def test_several_tasks_move_one_after_another_in_the_order_given(fake, ids, server):
    names = ["Buy oat milk", "Renew passport", "Review roadmap with Dana", "Call dentist"]
    held = await handles(server, *names)
    fake.requests.clear()
    text = await ok(server, "move_tasks", tasks=held, to_list="Work")
    assert [body["title"] for body in bodies(fake)] == names
    one = [*["GET"] * 3, "POST", *["GET"] * 3, "DELETE"]  # a task is finished before the next
    assert [method for method, _ in sent(fake)] == ["GET", *one * 4]
    lines = [await line_of(server, name) for name in names]
    assert text == "\n".join(["Moved 4 tasks.", "", *lines])
    assert [line.split("  ")[0] for line in lines] == held
    assert [task["title"] for task in fake.tasks_in(ids.work)][-4:] == names


async def test_a_task_named_twice_moves_once(fake, ids, server):
    [handle] = await handles(server, "Renew passport")
    fake.requests.clear()
    text = await ok(server, "move_tasks", tasks=[handle, handle.upper(), handle], to_list="Work")
    assert text == f"Moved 1 task.\n\n{await line_of(server, 'Renew passport')}"
    assert len(bodies(fake)) == 1
    assert len(titled(fake, ids.work, "Renew passport")) == 1


async def test_a_task_that_is_in_the_list_already_stays_as_it_is(fake, ids, server):
    slides, passport = await handles(server, "Prepare Q4 slides", "Renew passport")
    before = await line_of(server, "Prepare Q4 slides")
    fake.requests.clear()
    text = await ok(server, "move_tasks", tasks=[slides], to_list="work")
    assert text == f"Moved 1 task.\n\n{before}  + {ALREADY}"
    assert sent(fake) == [("GET", DELTA), ("GET", task_path(ids.work, ids.slides))]
    assert titled(fake, ids.work, "Prepare Q4 slides") == [ids.slides]

    text = await ok(server, "move_tasks", tasks=[slides, passport], to_list="Work")
    moved_line = await line_of(server, "Renew passport")
    assert text == f"Moved 2 tasks.\n\n{before}  + {ALREADY}\n{moved_line}"


async def test_the_list_is_named_as_everywhere_else(fake, ids, server):
    passport, dentist = await handles(server, "Renew passport", "Call dentist")
    text = await ok(server, "move_tasks", tasks=[passport], to_list="groceries")
    assert text.endswith("  [🛒 Groceries]")
    assert len(titled(fake, ids.groceries, "Renew passport")) == 1
    await ok(server, "move_tasks", tasks=[dentist], to_list=ids.team)
    assert len(titled(fake, ids.team, "Call dentist")) == 1


async def test_a_list_that_is_not_one_is_refused_before_anything_else(fake, ids, server):
    [handle] = await handles(server, "Renew passport")
    fake.requests.clear()
    assert await failed(server, "move_tasks", tasks=[handle, "zzzzz"], to_list="Nowhere") == (
        'Error executing tool move_tasks: No list matches "Nowhere". '
        "Lists: Tasks, Work, 🛒 Groceries, Flagged Emails, Team board."
    )
    assert sent(fake) == [("GET", DELTA)]


async def test_a_handle_that_names_no_task_gets_its_line_and_the_others_move(fake, ids, server):
    [handle] = await handles(server, "Renew passport")
    text = await ok(server, "move_tasks", tasks=["zzzzz", handle], to_list="Work")
    assert text == "\n".join(
        [
            "Moved 1 of 2 tasks.",
            "",
            UNKNOWN.format("zzzzz"),
            await line_of(server, "Renew passport"),
        ]
    )
    fake.requests.clear()
    assert await failed(server, "move_tasks", tasks=["zzzzz", "yyyyy"], to_list="Work") == (
        "\n".join(["No task was moved.", "", UNKNOWN.format("zzzzz"), UNKNOWN.format("yyyyy")])
    )
    assert [request.method for request in fake.requests] == ["GET"]


async def test_a_task_that_is_gone_says_so_and_loses_its_handle(fake, ids, server):
    names = ["Renew passport", "Buy oat milk", "Call dentist"]
    passport, milk, dentist = await handles(server, *names)
    await graph_request(fake, "DELETE", task_path(ids.default, ids.passport))
    await graph_request(fake, "DELETE", f"/me/todo/lists/{ids.groceries}")  # takes its tasks along
    fake.requests.clear()
    text = await ok(server, "move_tasks", tasks=[passport, milk, dentist], to_list="Work")
    moved_line = await line_of(server, "Call dentist")
    assert text == "\n".join(
        ["Moved 1 of 3 tasks.", "", GONE.format(passport), GONE.format(milk), moved_line]
    )
    assert sent(fake)[:2] == [("GET", DELTA), ("GET", task_path(ids.default, ids.passport))]
    assert not [path for _, path in sent(fake) if ids.groceries in path]  # its list says enough
    assert [body["title"] for body in bodies(fake)] == ["Call dentist"]
    for handle in (passport, milk):
        assert await failed(server, "get_tasks", tasks=[handle]) == UNKNOWN.format(handle)
