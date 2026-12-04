"""move_tasks: what it refuses before anything is changed, with the reason and what to do."""

import copy

import pytest
from fake_graph import FakeGraph
from mcp.server.mcpserver import MCPServer
from move_helpers import DELTA, bodies, handles, line_of, sent, task_path, titled
from server_harness import NOW, failed, ok, one_at_a_time, repeating, seed, serve

pytestmark = pytest.mark.anyio

FROM_FLAGGED = (
    "Not moved: a task of the flagged-emails list stands for a flagged email and stays there. "
    "To have it in another list, create a task there with create_tasks."
)
TO_FLAGGED = (
    "Not moved: the flagged-emails list holds flagged emails only, so no task can be moved "
    "into it. Name another list."
)
ATTACHMENTS = (
    "Not moved: this task has attachments, which this server cannot copy yet. "
    "Move it in the To Do app."
)
REPEATS = (
    "Not moved: this task repeats in a way this server cannot write again: its repetition ends, "
    "or follows a pattern such as the first Monday of every month. Move it in the To Do app."
)
ALREADY = "nothing was sent: the task is in this list already"
NO_RULE = "the repetition this completed task still carried was not copied"


def ends(task: dict) -> None:
    """Make the repetition of a stored task one that ends, as another app can set it."""
    task["recurrence"]["range"] |= {"type": "endDate", "endDate": "2027-01-03"}


def relative(task: dict) -> None:
    """Make the repetition of a stored task one on the first Monday of every month."""
    task["recurrence"]["pattern"] |= {
        "type": "relativeMonthly",
        "index": "first",
        "daysOfWeek": ["monday"],
    }


@pytest.fixture(name="fake")
def fake_fixture() -> FakeGraph:
    return FakeGraph(now=NOW)


@pytest.fixture(name="ids")
async def ids_fixture(fake):
    return await seed(fake)


@pytest.fixture(name="server")
def server_fixture(fake, ids, tmp_path, monkeypatch) -> MCPServer:
    one_at_a_time(monkeypatch)
    return serve(fake, tmp_path)


def everything(fake, ids) -> dict:
    """All the tasks of all the lists as they are stored, to see that nothing changed."""
    lists = (ids.default, ids.work, ids.groceries, ids.flagged, ids.team)
    return copy.deepcopy({list_id: fake.tasks_in(list_id) for list_id in lists})


async def test_a_task_of_the_flagged_emails_list_stays_there(fake, ids, server):
    [handle] = await handles(server, "Re: contract renewal")
    before = everything(fake, ids)
    fake.requests.clear()
    text = await failed(server, "move_tasks", tasks=[handle], to_list="Work")
    assert text == f"No task was moved.\n\n{handle}: {FROM_FLAGGED}"
    assert sent(fake) == [("GET", DELTA)]  # its list says it: not even the task is read
    assert everything(fake, ids) == before


async def test_no_task_moves_into_the_flagged_emails_list(fake, ids, server):
    [handle] = await handles(server, "Renew passport")
    before = everything(fake, ids)
    fake.requests.clear()
    text = await failed(server, "move_tasks", tasks=[handle], to_list="flagged emails")
    assert text == f"No task was moved.\n\n{handle}: {TO_FLAGGED}"
    assert sent(fake) == [("GET", DELTA)]
    assert everything(fake, ids) == before


async def test_a_task_of_the_flagged_emails_list_is_in_it_already(fake, ids, server):
    [handle] = await handles(server, "Re: contract renewal")
    text = await ok(server, "move_tasks", tasks=[handle], to_list="Flagged Emails")
    line = await line_of(server, "Re: contract renewal", list="Flagged Emails")
    assert text == f"Moved 1 task.\n\n{line}  + {ALREADY}"


async def test_a_task_with_attachments_is_not_moved(fake, ids, server):
    """Its repetition could be written again, its attachments cannot be copied."""
    [handle] = await handles(server, "Submit expense report")
    before = everything(fake, ids)
    fake.requests.clear()
    text = await failed(server, "move_tasks", tasks=[handle], to_list="Tasks")
    assert text == f"No task was moved.\n\n{handle}: {ATTACHMENTS}"
    assert sent(fake) == [("GET", DELTA), ("GET", task_path(ids.work, ids.expense))]
    assert everything(fake, ids) == before


@pytest.mark.parametrize("spoil", [ends, relative])
async def test_a_repetition_that_cannot_be_written_again_is_not_moved(fake, ids, server, spoil):
    """Written again it would be another rule: the task is left to the app that can move it."""
    task = fake.add_task(ids.default, "Stand-up", **repeating("2026-12-07"))
    spoil(fake.task(task))
    [handle] = await handles(server, "Stand-up")
    before = everything(fake, ids)
    fake.requests.clear()
    text = await failed(server, "move_tasks", tasks=[handle], to_list="Work")
    assert text == f"No task was moved.\n\n{handle}: {REPEATS}"
    assert "To Do app" in text
    assert sent(fake) == [("GET", DELTA), ("GET", task_path(ids.default, task))]
    assert everything(fake, ids) == before


@pytest.mark.parametrize("spoil", [ends, relative])
async def test_a_completed_task_moves_whatever_its_repetition_was(fake, ids, server, spoil):
    """What a repeating task leaves completed keeps a rule that no longer does anything."""
    [handle] = await handles(server, "Order veg box")
    await ok(server, "complete_tasks", tasks=[handle])
    [done] = [task for task in fake.tasks_in(ids.groceries) if task["status"] == "completed"]
    spoil(done)
    [handle] = await handles(server, "Order veg box", view="completed")
    fake.requests.clear()

    text = await ok(server, "move_tasks", tasks=[handle], to_list="Work")
    line = await line_of(server, "Order veg box", "completed")
    assert text == f"Moved 1 task.\n\n{line}  + {NO_RULE}"
    [sent_copy] = bodies(fake)
    assert "recurrence" not in sent_copy
    [made] = titled(fake, ids.work, "Order veg box")
    assert "recurrence" not in fake.task(made)
    assert [task["status"] for task in fake.tasks_in(ids.groceries)] == ["notStarted"] * 2


async def test_a_refusal_keeps_no_other_task_from_moving(fake, ids, server):
    names = ["Re: contract renewal", "Submit expense report", "Renew passport"]
    contract, expense, passport = await handles(server, *names)
    text = await ok(server, "move_tasks", tasks=[contract, expense, passport], to_list="groceries")
    moved_line = await line_of(server, "Renew passport", list="🛒 Groceries")
    assert text == "\n".join(
        [
            "Moved 1 of 3 tasks.",
            "",
            f"{contract}: {FROM_FLAGGED}",
            f"{expense}: {ATTACHMENTS}",
            moved_line,
        ]
    )
    assert titled(fake, ids.work, "Submit expense report") == [ids.expense]
    assert titled(fake, ids.flagged, "Re: contract renewal") == [ids.contract]
