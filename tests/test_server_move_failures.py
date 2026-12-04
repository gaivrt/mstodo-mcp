"""move_tasks when a request fails: what the line says, and what the two lists hold afterwards.

A request that breaks on the way has two forms: it never arrived, or it was carried out and only
its answer was lost. A line has to be true in both, and also when the connection stays down, so
that what would clean up fails as well.
"""

import pytest
from fake_graph import FakeGraph
from mcp.server.mcpserver import MCPServer
from move_helpers import (
    ERROR_500,
    LOST,
    TIMED_OUT,
    UNREACHABLE,
    bodies,
    copy_named,
    disturbed,
    either,
    essence,
    handles,
    line_of,
    on,
    sent,
    task_path,
    titled,
)
from server_harness import (
    NOW,
    TO_CHECK,
    LapsingAuth,
    failed,
    ok,
    one_at_a_time,
    seed,
    serve,
    timing_out,
    wall,
)

from mstodo_mcp.auth import NOT_SIGNED_IN

pytestmark = pytest.mark.anyio

TASK = "/tasks/[^/]+"  # how the path of a task ends: of the original, and later of its copy
GONE = (
    "{0}: This task no longer exists (deleted or moved in another app?). "
    "Run find_tasks to look it up again."
)
NOT_READ = (
    "{0}: Not moved: the task could not be read. {1} Nothing was changed: it is safe to try again."
)
NOT_COPIED = "{0}: Not moved: its copy could not be created. {1} Nothing was changed."
MAYBE_COPIED = (
    '{0}: May or may not have been copied to the list "Work". {1} The original is untouched. '
    "Before moving it again, look in that list with find_tasks and delete the copy if it is there."
)
NOT_MOVED = "{0}: Not moved. {1} The copy was deleted again, and the original is untouched."
COPY_LEFT = (
    "{0}: Not moved. {1} The copy could not be deleted again either. {2} It is still in the list "
    '"Work" as {3}: delete it with delete_tasks. The original is untouched.'
)
COPY_MAYBE_LEFT = (
    "{0}: Not moved. {1} Whether the copy was deleted again is not known. {2} It may still be in "
    'the list "Work" as {3}: delete it with delete_tasks if it is still there. '
    "The original is untouched."
)
IN_BOTH = (
    '{0}: Copied to the list "Work" as {2}, but the original could not be deleted. {1} The task '
    "is now in both lists, and {0} still names the original: delete one of the two with "
    "delete_tasks."
)
ORIGINAL_UNSURE = (
    '{0}: Copied to the list "Work" as {2}. Whether the original was deleted is not known. {1} '
    "Look at {0} with get_tasks: if it is still there, delete it with delete_tasks; if it is "
    "gone, the move is complete and the task goes by {2} from now on."
)
NOT_TRIED = (
    "{0}: Not attempted, as the connection or the sign-in failed on a task before it: "
    "this task is as it was."
)
STEP = "Step {0} could not be copied. {1}"
READ_BACK = "The copy could not be read back to be checked. {0}"
ONE_TO_CHECK = f"2 tasks: 1 not moved, 1 to check. {TO_CHECK}"
RAISED = "Error executing tool move_tasks: "  # before what a tool says when it gives up as a whole


@pytest.fixture(name="fake")
def fake_fixture() -> FakeGraph:
    return FakeGraph(now=NOW)


@pytest.fixture(name="ids")
async def ids_fixture(fake):
    return await seed(fake)


@pytest.fixture(name="server")
def server_fixture(fake, ids, tmp_path, monkeypatch) -> MCPServer:
    """A server whose requests all arrive: it looks up the handles and at what a move left."""
    one_at_a_time(monkeypatch)
    return serve(fake, tmp_path)


@pytest.fixture(name="pack")
def pack_fixture(fake, ids) -> str:
    """A task whose move takes every kind of request: it has steps, and a link."""
    task = fake.add_task(ids.default, "Pack", dueDateTime=wall("2026-12-07"))
    fake.add_step(ids.default, task, "Tent")
    fake.add_step(ids.default, task, "Stove", checked=True)
    fake.add_link(ids.default, task, url="https://example.com/list", name="List")
    return task


@pytest.fixture(name="held")
async def held_fixture(fake, server, pack) -> list[str]:
    """The handles of the task that meets the failure and of the one named after it."""
    found = await handles(server, "Pack", "Renew passport")
    fake.requests.clear()
    return found


def state(fake, ids, pack: str) -> tuple[bool, int]:
    """Whether the original still is in its list, and how many copies the target list holds."""
    return pack in titled(fake, ids.default, "Pack"), len(titled(fake, ids.work, "Pack"))


async def shown(server, handle: str) -> str:
    """The first two lines get_tasks shows for a handle: the task, and the list it is in."""
    return "\n".join((await ok(server, "get_tasks", tasks=[handle])).split("\n")[:2])


def answer(summary: str, *lines: str) -> str:
    return "\n".join([summary, "", *lines])


# --- reading the original ------------------------------------------------------------------


@pytest.mark.parametrize("ending", [TASK, "/checklistItems", "/linkedResources"])
async def test_a_task_that_cannot_be_read_is_as_it_was(
    fake, ids, server, pack, held, tmp_path, ending
):
    before = essence(fake, pack)
    troubled = serve(fake, tmp_path, transport=disturbed(fake, on("GET", ending), 500))
    text = await ok(troubled, "move_tasks", tasks=held, to_list="Work")
    passport = await line_of(server, "Renew passport")  # a refusal by Graph stops nothing
    assert text == answer("Moved 1 of 2 tasks.", NOT_READ.format(held[0], ERROR_500), passport)
    assert state(fake, ids, pack) == (True, 0) and essence(fake, pack) == before
    assert [body["title"] for body in bodies(fake)] == ["Renew passport"]


async def test_a_connection_that_breaks_while_reading_stops_the_call(
    fake, ids, server, pack, held, tmp_path
):
    troubled = serve(fake, tmp_path, transport=disturbed(fake, on("GET", TASK), "never"))
    text = await failed(troubled, "move_tasks", tasks=held, to_list="Work")
    assert text == answer(
        "No task was moved.", NOT_READ.format(held[0], UNREACHABLE), NOT_TRIED.format(held[1])
    )
    assert {method for method, _ in sent(fake)} == {"GET"}
    assert state(fake, ids, pack) == (True, 0)


@pytest.mark.parametrize(
    ("how", "said"),
    [(500, ERROR_500), ("never", f"{UNREACHABLE} Check the network connection and try again.")],
)
async def test_nothing_is_tried_while_the_lists_cannot_be_read(
    fake, ids, pack, held, tmp_path, how, said
):
    troubled = serve(fake, tmp_path, transport=disturbed(fake, on("GET", "/delta"), how))
    assert await failed(troubled, "move_tasks", tasks=held, to_list="Work") == f"{RAISED}{said}"
    assert len(fake.requests) <= 1 and state(fake, ids, pack) == (True, 0)


# --- the copy -------------------------------------------------------------------------------


async def test_a_copy_that_graph_refuses_changes_nothing(fake, ids, server, pack, held, tmp_path):
    before = essence(fake, pack)
    troubled = serve(fake, tmp_path, transport=disturbed(fake, on("POST", "/tasks"), 500))
    text = await ok(troubled, "move_tasks", tasks=held, to_list="Work")
    passport = await line_of(server, "Renew passport")
    assert text == answer("Moved 1 of 2 tasks.", NOT_COPIED.format(held[0], ERROR_500), passport)
    assert state(fake, ids, pack) == (True, 0) and essence(fake, pack) == before


@pytest.mark.parametrize(
    ("how", "why", "copies"),
    [
        ("never", UNREACHABLE, 0),
        ("lost", LOST, 1),
        ("down", UNREACHABLE, 0),
        (504, TIMED_OUT.format("POST"), 0),
    ],
)
async def test_a_copy_whose_request_broke_may_be_there(
    fake, ids, server, pack, held, tmp_path, how, why, copies
):
    """Nothing tells whether Graph got it: it is not sent again, and nothing after it is sent."""
    before = essence(fake, pack)
    troubled = serve(fake, tmp_path, transport=disturbed(fake, on("POST", "/tasks"), how))
    text = await failed(troubled, "move_tasks", tasks=held, to_list="Work")
    assert text == answer(
        ONE_TO_CHECK, MAYBE_COPIED.format(held[0], why), NOT_TRIED.format(held[1])
    )
    assert state(fake, ids, pack) == (True, copies) and essence(fake, pack) == before
    methods = [method for method, _ in sent(fake)]
    assert methods.count("POST") <= 1  # never a second try, which could make a second copy
    assert methods[-1] != "DELETE" and methods.count("GET") == 4  # and nothing after it
    assert await shown(server, held[0]) == f"{held[0]}  Pack\nList: Tasks"
    assert titled(fake, ids.work, "Renew passport") == []


# --- the steps and the look at the copy ------------------------------------------------------


@pytest.mark.parametrize("nth", [1, 2])
async def test_a_step_that_graph_refuses_takes_the_copy_back(
    fake, ids, server, pack, held, tmp_path, nth
):
    before = essence(fake, pack)
    hit = on("POST", "/checklistItems", nth)
    troubled = serve(fake, tmp_path, transport=disturbed(fake, hit, 500))
    text = await ok(troubled, "move_tasks", tasks=held, to_list="Work")
    line = NOT_MOVED.format(held[0], STEP.format(nth, ERROR_500))
    assert text == answer("Moved 1 of 2 tasks.", line, await line_of(server, "Renew passport"))
    assert state(fake, ids, pack) == (True, 0) and essence(fake, pack) == before
    first, second = [path for method, path in sent(fake) if method == "DELETE"]
    assert first.startswith(f"/me/todo/lists/{ids.work}/tasks/")  # the copy, and nothing else
    assert second == task_path(ids.default, ids.passport)


@pytest.mark.parametrize(
    ("how", "why"), [("never", UNREACHABLE), ("lost", LOST), (504, TIMED_OUT.format("POST"))]
)
async def test_a_step_whose_request_broke_takes_the_copy_back_and_stops_the_call(
    fake, ids, pack, held, tmp_path, how, why
):
    before = essence(fake, pack)
    hit = on("POST", "/checklistItems")
    troubled = serve(fake, tmp_path, transport=disturbed(fake, hit, how))
    text = await failed(troubled, "move_tasks", tasks=held, to_list="Work")
    line = NOT_MOVED.format(held[0], STEP.format(1, why))
    assert text == answer("No task was moved.", line, NOT_TRIED.format(held[1]))
    assert state(fake, ids, pack) == (True, 0) and essence(fake, pack) == before
    assert sent(fake)[-1][0] == "DELETE"


@pytest.mark.parametrize("ending", [TASK, "/checklistItems", "/linkedResources"])
async def test_a_copy_that_cannot_be_read_back_is_taken_back(
    fake, ids, server, pack, held, tmp_path, ending
):
    """Unseen it is not trusted: the original stays, and the copy goes."""
    before = essence(fake, pack)
    hit = on("GET", ending, 2)  # the first one reads the original
    troubled = serve(fake, tmp_path, transport=disturbed(fake, hit, 500))
    text = await ok(troubled, "move_tasks", tasks=held, to_list="Work")
    line = NOT_MOVED.format(held[0], READ_BACK.format(ERROR_500))
    assert text == answer("Moved 1 of 2 tasks.", line, await line_of(server, "Renew passport"))
    assert state(fake, ids, pack) == (True, 0) and essence(fake, pack) == before


async def test_a_look_at_the_copy_that_breaks_takes_it_back_and_stops_the_call(
    fake, ids, pack, held, tmp_path
):
    troubled = serve(fake, tmp_path, transport=disturbed(fake, on("GET", TASK, 2), "never"))
    text = await failed(troubled, "move_tasks", tasks=held, to_list="Work")
    line = NOT_MOVED.format(held[0], READ_BACK.format(UNREACHABLE))
    assert text == answer("No task was moved.", line, NOT_TRIED.format(held[1]))
    assert state(fake, ids, pack) == (True, 0)


@pytest.mark.parametrize(
    ("hit", "problem", "steps"),
    [
        (on("POST", "/checklistItems"), STEP.format(1, UNREACHABLE), 0),
        (on("POST", "/checklistItems", 2), STEP.format(2, UNREACHABLE), 1),
        (on("GET", TASK, 2), READ_BACK.format(UNREACHABLE), 2),
    ],
    ids=["step 1", "step 2", "read-back"],
)
async def test_a_connection_that_stays_down_leaves_a_copy_to_delete(
    fake, ids, server, pack, held, tmp_path, hit, problem, steps
):
    """The request that would take the copy back does not arrive either."""
    before = essence(fake, pack)
    troubled = serve(fake, tmp_path, transport=disturbed(fake, hit, "down"))
    text = await failed(troubled, "move_tasks", tasks=held, to_list="Work")
    left = copy_named(text)
    line = COPY_MAYBE_LEFT.format(held[0], problem, UNREACHABLE, left)
    assert text == answer(ONE_TO_CHECK, line, NOT_TRIED.format(held[1]))
    assert state(fake, ids, pack) == (True, 1) and essence(fake, pack) == before
    [made] = titled(fake, ids.work, "Pack")
    assert len(fake.task(made)["checklistItems"]) == steps

    # Each of the two has its handle, and the one the line gives deletes the copy.
    assert left != held[0]
    assert await shown(server, left) == f"{left}  Pack\nList: Work"
    assert await shown(server, held[0]) == f"{held[0]}  Pack\nList: Tasks"
    await ok(server, "delete_tasks", tasks=[left])
    assert state(fake, ids, pack) == (True, 0)


async def test_a_copy_that_cannot_be_taken_back_is_named_with_its_handle(
    fake, ids, server, pack, held, tmp_path
):
    before = essence(fake, pack)
    hit = either(on("POST", "/checklistItems"), on("DELETE", TASK))
    troubled = serve(fake, tmp_path, transport=disturbed(fake, hit, 500))
    text = await ok(troubled, "move_tasks", tasks=held, to_list="Work")
    left = copy_named(text)
    line = COPY_LEFT.format(held[0], STEP.format(1, ERROR_500), ERROR_500, left)
    passport = await line_of(server, "Renew passport")  # two refusals by Graph stop nothing
    assert text == answer(f"2 tasks: 1 moved, 1 to check. {TO_CHECK}", line, passport)
    assert state(fake, ids, pack) == (True, 1) and essence(fake, pack) == before
    assert await shown(server, left) == f"{left}  Pack\nList: Work"
    assert await shown(server, held[0]) == f"{held[0]}  Pack\nList: Tasks"


# --- the original ------------------------------------------------------------------------------


async def test_an_original_that_graph_will_not_delete_leaves_the_task_in_both_lists(
    fake, ids, server, pack, held, tmp_path
):
    before = essence(fake, pack)
    troubled = serve(fake, tmp_path, transport=disturbed(fake, on("DELETE", TASK), 500))
    text = await ok(troubled, "move_tasks", tasks=held, to_list="Work")
    made = copy_named(text)
    passport = await line_of(server, "Renew passport")
    line = IN_BOTH.format(held[0], ERROR_500, made)
    assert text == answer(f"2 tasks: 1 moved, 1 to check. {TO_CHECK}", line, passport)
    [copy] = titled(fake, ids.work, "Pack")
    assert essence(fake, copy) == before == essence(fake, pack)

    # The handle given still names the original, the copy has its own: either can be deleted.
    assert made != held[0]
    assert await shown(server, held[0]) == f"{held[0]}  Pack\nList: Tasks"
    assert await shown(server, made) == f"{made}  Pack\nList: Work"
    await ok(server, "delete_tasks", tasks=[held[0]])
    assert state(fake, ids, pack) == (False, 1)
    assert await shown(server, made) == f"{made}  Pack\nList: Work"


@pytest.mark.parametrize(
    ("how", "why", "left"),
    [("never", UNREACHABLE, True), ("lost", LOST, False), ("down", UNREACHABLE, True)],
)
async def test_an_original_whose_delete_broke_is_to_look_at(
    fake, ids, server, pack, held, tmp_path, how, why, left
):
    """The copy is whole and has its handle; of the original nothing is known."""
    before = essence(fake, pack)
    troubled = serve(fake, tmp_path, transport=disturbed(fake, on("DELETE", TASK), how))
    text = await failed(troubled, "move_tasks", tasks=held, to_list="Work")
    made = copy_named(text)
    line = ORIGINAL_UNSURE.format(held[0], why, made)
    assert text == answer(ONE_TO_CHECK, line, NOT_TRIED.format(held[1]))
    assert state(fake, ids, pack) == (left, 1)
    [copy] = titled(fake, ids.work, "Pack")
    assert essence(fake, copy) == before

    # What the line says to do tells which of the two forms it was.
    assert made != held[0]
    assert await shown(server, made) == f"{made}  Pack\nList: Work"
    if left:
        assert await shown(server, held[0]) == f"{held[0]}  Pack\nList: Tasks"
        await ok(server, "delete_tasks", tasks=[held[0]])
        assert state(fake, ids, pack) == (False, 1)
    else:
        assert await failed(server, "get_tasks", tasks=[held[0]]) == GONE.format(held[0])


async def test_a_delete_that_times_out_once_is_seen_to_have_worked(
    fake, ids, server, pack, held, tmp_path
):
    """Sent again it meets its own work: Graph says that the task is gone, which is as good."""
    troubled = serve(fake, tmp_path, transport=timing_out(fake))
    text = await ok(troubled, "move_tasks", tasks=held[:1], to_list="Work")
    assert text == f"Moved 1 task.\n\n{await line_of(server, 'Pack')}"
    assert state(fake, ids, pack) == (False, 1)
    assert await shown(server, held[0]) == f"{held[0]}  Pack\nList: Work"


async def test_a_delete_that_keeps_timing_out_is_to_look_at(
    fake, ids, server, pack, held, tmp_path
):
    troubled = serve(fake, tmp_path, transport=timing_out(fake, 4))
    text = await failed(troubled, "move_tasks", tasks=held, to_list="Work")
    line = ORIGINAL_UNSURE.format(held[0], TIMED_OUT.format("DELETE"), copy_named(text))
    assert text == answer(ONE_TO_CHECK, line, NOT_TRIED.format(held[1]))
    assert state(fake, ids, pack) == (False, 1)


# --- the sign-in -------------------------------------------------------------------------------


async def test_without_a_sign_in_nothing_is_tried(fake, ids, pack, held, tmp_path):
    troubled = serve(fake, tmp_path, auth=LapsingAuth(fake, 0))
    text = await failed(troubled, "move_tasks", tasks=held, to_list="Work")
    assert text == f"{RAISED}{NOT_SIGNED_IN}"
    assert fake.requests == []


@pytest.mark.parametrize(
    ("requests", "line", "summary", "copies"),
    [
        (1, NOT_READ.format("{0}", NOT_SIGNED_IN), "No task was moved.", 0),
        (4, NOT_COPIED.format("{0}", NOT_SIGNED_IN), "No task was moved.", 0),
        (
            5,
            COPY_LEFT.format("{0}", STEP.format(1, NOT_SIGNED_IN), NOT_SIGNED_IN, "{1}"),
            ONE_TO_CHECK,
            1,
        ),
        (10, IN_BOTH.format("{0}", NOT_SIGNED_IN, "{1}"), ONE_TO_CHECK, 1),
    ],
    ids=["reading", "the copy", "a step", "the original"],
)
async def test_a_sign_in_that_is_lost_on_the_way_stops_the_call(
    fake, ids, server, pack, held, tmp_path, requests, line, summary, copies
):
    """The request it was lost on was not sent, so the line knows what there is."""
    before = essence(fake, pack)
    troubled = serve(fake, tmp_path, auth=LapsingAuth(fake, requests))
    text = await failed(troubled, "move_tasks", tasks=held, to_list="Work")
    made = copy_named(text) if copies else ""
    assert text == answer(summary, line.format(held[0], made), NOT_TRIED.format(held[1]))
    assert len(fake.requests) == requests
    assert state(fake, ids, pack) == (True, copies) and essence(fake, pack) == before
    if copies:
        assert await shown(server, made) == f"{made}  Pack\nList: Work"
        assert await shown(server, held[0]) == f"{held[0]}  Pack\nList: Tasks"
