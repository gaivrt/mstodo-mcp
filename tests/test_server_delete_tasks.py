"""delete_tasks through the real server: what it says of each task, and what it forgets."""

import pytest
from fake_graph import FakeGraph
from server_harness import (
    NOW,
    TO_CHECK,
    LapsingAuth,
    breaking,
    call,
    failed,
    graph_request,
    misplace,
    ok,
    one_at_a_time,
    seed,
    serve,
    task_lines,
    text_of,
    timing_out,
)

from mstodo_mcp.auth import NOT_SIGNED_IN

pytestmark = pytest.mark.anyio

DELTA = "/me/todo/lists/delta"
NOTE = (
    "Each deleted task is shown below as it was; it no longer exists and its handle no longer "
    "works."
)
UNKNOWN = "{0}: Unknown task '{0}'. Run find_tasks to look it up first."
GONE = (
    "{0}: This task no longer exists (deleted or moved in another app?). "
    "Run find_tasks to look it up again."
)
ALREADY_GONE = "{0}: This task was already gone: there was nothing to delete."
UNREACHABLE = "No valid answer from Microsoft Graph (ConnectError: All connection attempts failed)."
NOT_DELETED = "The task was not deleted: it is safe to try again."
MAYBE_DELETED = (
    "The task may or may not have been deleted: check with get_tasks before trying again."
)


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph(now=NOW)


@pytest.fixture
async def ids(fake):
    return await seed(fake)


@pytest.fixture
def server(fake, ids, tmp_path):
    return serve(fake, tmp_path)


@pytest.fixture
async def lines(fake, server) -> dict[str, str]:
    """The line of every open task by title, as one find_tasks call shows them."""
    found = task_lines(await ok(server, "find_tasks"))
    fake.requests.clear()
    return {line.split("  ")[1]: line for line in found}


def handle(line: str) -> str:
    return line.split("  ")[0]


def sent(fake: FakeGraph) -> list[tuple[str, str]]:
    return [(request.method, request.path) for request in fake.requests]


def task_path(list_id: str, task_id: str) -> str:
    return f"/me/todo/lists/{list_id}/tasks/{task_id}"


async def known(server, ref: str) -> bool:
    """Whether the server still knows the handle ``ref``."""
    return text_of(await call(server, "get_tasks", tasks=[ref])) != UNKNOWN.format(ref)


# --- tasks that go -----------------------------------------------------------------------


async def test_tasks_are_deleted_and_shown_as_they_were(fake, ids, server, lines):
    dentist, milk = lines["Call dentist"], lines["Buy oat milk"]
    text = await ok(server, "delete_tasks", tasks=[handle(dentist), handle(milk)])
    assert text.split("\n") == [f"Deleted 2 tasks. {NOTE}", "", dentist, milk]
    first, second = task_path(ids.default, ids.dentist), task_path(ids.groceries, ids.milk)
    assert sent(fake)[0] == ("GET", DELTA)
    assert sorted(sent(fake)[1:]) == sorted(
        [("GET", first), ("DELETE", first), ("GET", second), ("DELETE", second)]
    )
    assert [task["title"] for task in fake.tasks_in(ids.groceries)] == ["Order veg box"]
    assert not await known(server, handle(dentist)) and not await known(server, handle(milk))


async def test_a_task_is_read_before_it_is_deleted(fake, ids, server, lines):
    expense = lines["Submit expense report"]  # with steps, a link, an attachment, a repetition
    text = await ok(server, "delete_tasks", tasks=[handle(expense)])
    assert text.split("\n") == [f"Deleted 1 task. {NOTE}", "", expense]
    path = task_path(ids.work, ids.expense)
    assert sent(fake) == [("GET", DELTA), ("GET", path), ("DELETE", path)]
    with pytest.raises(KeyError):
        fake.task(ids.expense)


async def test_a_task_named_twice_counts_once_where_it_is_named_first(fake, ids, server, lines):
    dentist, milk = lines["Call dentist"], lines["Buy oat milk"]
    refs = [handle(milk), handle(dentist), f" {handle(milk).upper()} ", ids.milk]
    text = await ok(server, "delete_tasks", tasks=refs)
    assert text.split("\n") == [f"Deleted 2 tasks. {NOTE}", "", milk, dentist]
    assert len(fake.requests) == 5


async def test_a_completed_task_is_deleted_like_an_open_one(fake, ids, server):
    [flights] = task_lines(await ok(server, "find_tasks", view="completed"))
    text = await ok(server, "delete_tasks", tasks=[handle(flights)])
    assert text.split("\n")[2].startswith(f"{handle(flights)}  Book flights  (completed ")
    assert [task["title"] for task in fake.tasks_in(ids.default)] == [
        "Call dentist",
        "Renew passport",
    ]


async def test_tasks_are_deleted_several_at_a_time_but_never_more_than_four(fake, server, lines):
    fake.peak_in_flight = 0
    text = await ok(server, "delete_tasks", tasks=[handle(line) for line in lines.values()])
    assert text.split("\n") == [f"Deleted 8 tasks. {NOTE}", "", *lines.values()]
    assert 1 < fake.peak_in_flight <= 4
    assert len(fake.requests) == 17


# --- tasks that are not there ------------------------------------------------------------


async def test_an_unknown_handle_fails_alone(fake, ids, server, lines):
    dentist = lines["Call dentist"]
    text = await ok(server, "delete_tasks", tasks=["zzzzz", handle(dentist)])
    assert text.split("\n") == [
        f"Deleted 1 of 2 tasks. {NOTE}",
        "",
        UNKNOWN.format("zzzzz"),
        dentist,
    ]


async def test_nothing_is_asked_of_graph_when_no_handle_is_known(fake, server):
    text = await failed(server, "delete_tasks", tasks=["zzzzz", "yyyyy", "zzzzz"])
    assert text.split("\n") == [
        "No task was deleted.",
        "",
        UNKNOWN.format("zzzzz"),
        UNKNOWN.format("yyyyy"),
    ]
    assert fake.requests == []


async def test_a_task_that_was_already_gone_is_said_to_be_so(fake, ids, server, lines):
    dentist, milk = handle(lines["Call dentist"]), lines["Buy oat milk"]
    await graph_request(fake, "DELETE", task_path(ids.default, ids.dentist))  # in another app
    text = await ok(server, "delete_tasks", tasks=[dentist, handle(milk)])
    assert text.split("\n") == [
        f"Deleted 1 of 2 tasks. {NOTE}",
        "",
        ALREADY_GONE.format(dentist),
        milk,
    ]
    assert not await known(server, dentist)


async def test_nothing_but_tasks_that_were_gone_is_an_error_that_says_so(fake, ids, server, lines):
    dentist = handle(lines["Call dentist"])
    await graph_request(fake, "DELETE", task_path(ids.default, ids.dentist))
    text = await failed(server, "delete_tasks", tasks=[dentist])
    assert text.split("\n") == ["No task was deleted.", "", ALREADY_GONE.format(dentist)]


async def test_the_tasks_of_a_list_that_is_gone_went_with_it(fake, ids, server, lines):
    slides = handle(lines["Prepare Q4 slides"])
    await graph_request(fake, "DELETE", f"/me/todo/lists/{ids.work}")
    fake.requests.clear()
    text = await failed(server, "delete_tasks", tasks=[slides])
    assert text.split("\n")[2] == ALREADY_GONE.format(slides)
    assert sent(fake) == [("GET", DELTA)]
    assert not await known(server, slides)


async def test_a_task_that_was_moved_is_not_called_gone_for_good(
    fake, ids, server, lines, tmp_path
):
    """It is in another list now: what find_tasks then shows can still be deleted."""
    milk = handle(lines["Buy oat milk"])
    misplace(tmp_path, ids.default, ids.milk)  # remembered in a list that it is not in
    text = await failed(server, "delete_tasks", tasks=[milk])
    assert text.split("\n") == ["No task was deleted.", "", GONE.format(milk)]
    assert sent(fake) == [("GET", DELTA), ("GET", task_path(ids.default, ids.milk))]
    assert fake.task(ids.milk)["title"] == "Buy oat milk"
    assert not await known(server, milk)


# --- failures while running --------------------------------------------------------------


async def test_what_graph_refuses_is_said_as_graph_says_it(fake, ids, tmp_path, lines):
    server = serve(fake, tmp_path, transport=breaking(fake, 3, status=500))  # the DELETE
    dentist = handle(lines["Call dentist"])
    text = await failed(server, "delete_tasks", tasks=[dentist])
    assert text.split("\n") == [
        "No task was deleted.",
        "",
        f"{dentist}: Graph API error 500 (InternalServerError): Injected failure.",
    ]
    assert fake.task(ids.dentist) and await known(server, dentist)


async def test_a_task_that_could_not_be_read_is_not_deleted(fake, ids, tmp_path, lines):
    server = serve(fake, tmp_path, transport=breaking(fake, 2, 3))  # the GET and its second try
    dentist = handle(lines["Call dentist"])
    text = await failed(server, "delete_tasks", tasks=[dentist])
    assert text.split("\n")[2] == f"{dentist}: {UNREACHABLE} {NOT_DELETED}"
    assert sent(fake) == [("GET", DELTA)]
    assert fake.task(ids.dentist) and await known(server, dentist)


async def test_a_delete_that_does_not_get_through_may_have_happened_all_the_same(
    fake, ids, tmp_path, lines
):
    server = serve(fake, tmp_path, transport=breaking(fake, 3))  # the DELETE never arrives
    dentist = handle(lines["Call dentist"])
    text = await failed(server, "delete_tasks", tasks=[dentist])
    assert text.split("\n") == [
        f"1 task: 1 to check. {TO_CHECK}",  # not "No task was deleted.": that is not known
        "",
        f"{dentist}: {UNREACHABLE} {MAYBE_DELETED}",
    ]
    assert await known(server, dentist)  # so that get_tasks can still tell


async def test_a_delete_that_graph_answers_with_504_to_the_end_may_have_happened(
    fake, ids, tmp_path, lines, monkeypatch
):
    """After the last attempt nothing says whether Graph carried it out; here it did."""
    one_at_a_time(monkeypatch)  # the dentist is the first to be deleted, the milk comes after
    server = serve(fake, tmp_path, transport=timing_out(fake, times=4))
    dentist, milk = handle(lines["Call dentist"]), lines["Buy oat milk"]
    text = await ok(server, "delete_tasks", tasks=[dentist, "zzzzz", handle(milk)])
    assert text.split("\n") == [
        f"3 tasks: 1 deleted, 1 not deleted, 1 to check. {TO_CHECK} {NOTE}",
        "",
        f"{dentist}: No valid answer from Microsoft Graph (ReadTimeout: Graph answered DELETE "
        "with 504 Gateway Timeout: the request may or may not have been carried out). "
        f"{MAYBE_DELETED}",
        UNKNOWN.format("zzzzz"),
        milk,
    ]
    deletes = [path for method, path in sent(fake) if method == "DELETE"]
    assert deletes == [task_path(ids.default, ids.dentist)] * 4 + [
        task_path(ids.groceries, ids.milk)
    ]
    assert await known(server, dentist)  # get_tasks tells that the task is gone
    with pytest.raises(KeyError):
        fake.task(ids.dentist)


async def test_a_task_that_was_read_and_is_not_there_to_delete_was_deleted(
    fake, ids, tmp_path, lines
):
    """Graph carried the DELETE out but answered 504: the second try finds nothing to delete."""
    server = serve(fake, tmp_path, transport=timing_out(fake))
    dentist = lines["Call dentist"]
    text = await ok(server, "delete_tasks", tasks=[handle(dentist)])
    assert text.split("\n") == [f"Deleted 1 task. {NOTE}", "", dentist]  # as it was read
    path = task_path(ids.default, ids.dentist)
    assert sent(fake) == [("GET", DELTA), ("GET", path), ("DELETE", path), ("DELETE", path)]
    assert not await known(server, handle(dentist))


async def test_a_lost_sign_in_is_said_for_every_task_it_stopped(fake, ids, tmp_path, lines):
    server = serve(fake, tmp_path, auth=LapsingAuth(fake, 1))  # enough to enumerate the lists
    refs = [handle(lines["Call dentist"]), handle(lines["Buy oat milk"])]
    text = await failed(server, "delete_tasks", tasks=refs)
    assert text.split("\n") == [
        "No task was deleted.",
        "",
        *(f"{ref}: {NOT_SIGNED_IN}" for ref in refs),
    ]
    assert fake.task(ids.dentist) and fake.task(ids.milk)
