"""move_tasks when Graph makes something else of the copy: it goes again, the original stays."""

import pytest
from fake_graph import FakeGraph
from mcp.server.mcpserver import MCPServer
from move_helpers import (
    ERROR_500,
    bodies,
    copy_named,
    disturbed,
    essence,
    handles,
    line_of,
    on,
    sent,
    spoiling,
    task_path,
    titled,
)
from repeat_helpers import shown, weekly
from server_harness import NOW, TO_CHECK, failed, ok, one_at_a_time, seed, serve, wall

pytestmark = pytest.mark.anyio

HTML = "<p>para <b>bold</b></p><ul><li>item</li></ul>"  # what real Graph was seen to make text of
DIFFERENT = (
    "The copy came out different from the original in: {0}. "
    "This server cannot move this task as it is: move it in the To Do app."
)
NOT_MOVED = "{0}: Not moved. {1} The copy was deleted again, and the original is untouched."
COPY_LEFT = (
    "{0}: Not moved. {1} The copy could not be deleted again either. {2} It is still in the list "
    '"Work" as {3}: delete it with delete_tasks. The original is untouched.'
)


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


def rich(fake, ids) -> str:
    """A task that has every part a move keeps, but the completion date."""
    task = fake.add_task(
        ids.default,
        "Plan the quarter",
        body={"content": "a note", "contentType": "text"},
        importance="high",
        categories=["Red", "Blue"],
        status="inProgress",
        startDateTime=wall("2026-12-01"),
        reminderDateTime=wall("2026-12-06T09:30:00"),
        isReminderOn=True,
        **weekly("2026-12-04", "friday"),
    )
    fake.add_step(ids.default, task, "Collect numbers", checked=True)
    fake.add_step(ids.default, task, "Write it up")
    fake.add_link(ids.default, task, url="https://example.com/plan", name="Plan", app="Browser")
    return task


async def refused(fake, ids, server, title: str, task: str, view: str = "open") -> str:
    """Try to move the one task to Work, which must fail and leave it as it was; the answer."""
    before = essence(fake, task)
    [handle] = await handles(server, title, view=view, list=ids.default)
    fake.requests.clear()
    text = await failed(server, "move_tasks", tasks=[handle], to_list="Work")
    assert essence(fake, task) == before
    assert titled(fake, ids.default, title) == [task] and titled(fake, ids.work, title) == []
    [deleted] = [path for method, path in sent(fake) if method == "DELETE"]
    assert deleted.startswith(f"/me/todo/lists/{ids.work}/tasks/")  # the copy, and nothing else
    assert text.startswith(f"No task was moved.\n\n{handle}: Not moved. ")
    return text.removeprefix(f"No task was moved.\n\n{handle}: ")


SPOILS = {
    "title": lambda task: task.update(title="Plan the quarter!"),
    "note": lambda task: task.update(body={"content": "a note?", "contentType": "text"}),
    "importance": lambda task: task.update(importance="normal"),
    "categories": lambda task: task.update(categories=["Red"]),
    "status": lambda task: task.update(status="notStarted"),
    "due date": lambda task: task.update(dueDateTime=shown("2026-12-11")),
    "start date": lambda task: task.pop("startDateTime"),
    "reminder": lambda task: task.update(isReminderOn=False),
    "repetition": lambda task: task["recurrence"]["pattern"].update(interval=2),
    "steps": lambda task: task["checklistItems"].reverse(),
    "links": lambda task: task["linkedResources"][0].update(webUrl="https://example.com/other"),
}


@pytest.mark.parametrize("part", SPOILS)
async def test_whatever_part_differs_is_named_and_the_copy_goes(fake, ids, tmp_path, server, part):
    task = rich(fake, ids)
    changing = serve(fake, tmp_path, transport=spoiling(fake, SPOILS[part]))
    said = await refused(fake, ids, changing, "Plan the quarter", task)
    assert said == NOT_MOVED.format("", DIFFERENT.format(part)).removeprefix(": ")


async def test_a_completion_on_another_day_is_named(fake, ids, tmp_path, server):
    def spoil(task: dict) -> None:
        task["completedDateTime"] = shown("2026-12-02")

    changing = serve(fake, tmp_path, transport=spoiling(fake, spoil))
    said = await refused(fake, ids, changing, "Book flights", ids.flights, view="completed")
    assert said == NOT_MOVED.format("", DIFFERENT.format("completion date")).removeprefix(": ")


async def test_the_parts_that_differ_are_named_in_one_line(fake, ids, tmp_path, server):
    def spoil(task: dict) -> None:
        task["checklistItems"].pop()
        task["title"] = "Plan"
        task["linkedResources"].clear()

    task = rich(fake, ids)
    changing = serve(fake, tmp_path, transport=spoiling(fake, spoil))
    said = await refused(fake, ids, changing, "Plan the quarter", task)
    assert said == NOT_MOVED.format("", DIFFERENT.format("title, steps, links")).removeprefix(": ")


async def test_a_formatted_note_that_graph_makes_plain_text_of_is_not_moved(fake, ids, server):
    """Real Graph kept the words of an html note and dropped what formatted them."""
    task = fake.add_task(ids.default, "Minutes")
    fake.task(task)["body"] = {"content": HTML, "contentType": "html"}  # as another app left it
    said = await refused(fake, ids, server, "Minutes", task)
    assert said == NOT_MOVED.format("", DIFFERENT.format("note")).removeprefix(": ")
    assert bodies(fake) == [{"title": "Minutes", "body": {"content": HTML, "contentType": "html"}}]


async def test_a_due_date_that_is_no_day_of_the_rule_is_not_moved(fake, ids, server):
    """Graph puts such a task on the next day of its rule: the copy would be due another day."""
    task = fake.add_task(ids.default, "Review", **weekly("2026-12-04", "friday"))
    fake.task(task)["dueDateTime"] = shown("2026-12-05")  # a Saturday, as another app can set it
    said = await refused(fake, ids, server, "Review", task)
    assert said == NOT_MOVED.format("", DIFFERENT.format("due date")).removeprefix(": ")
    assert bodies(fake) == [{"title": "Review", **weekly("2026-12-05", "friday")}]


async def test_a_differing_copy_that_cannot_be_deleted_is_named_with_its_handle(
    fake, ids, tmp_path, server
):
    task = fake.add_task(ids.default, "Minutes")
    fake.task(task)["body"] = {"content": HTML, "contentType": "html"}
    held = await handles(server, "Minutes", "Renew passport")
    troubled = serve(fake, tmp_path, transport=disturbed(fake, on("DELETE", "/tasks/[^/]+"), 500))
    text = await ok(troubled, "move_tasks", tasks=held, to_list="Work")
    left = copy_named(text)
    line = COPY_LEFT.format(held[0], DIFFERENT.format("note"), ERROR_500, left)
    passport = await line_of(server, "Renew passport")
    assert text == "\n".join([f"2 tasks: 1 moved, 1 to check. {TO_CHECK}", "", line, passport])
    assert titled(fake, ids.default, "Minutes") == [task]
    [made] = titled(fake, ids.work, "Minutes")
    assert fake.task(made)["body"]["contentType"] == "text"
    shown_copy = await ok(server, "get_tasks", tasks=[left])
    assert shown_copy.startswith(f"{left}  Minutes\nList: Work\n")
    assert ("DELETE", task_path(ids.default, task)) not in sent(fake)
