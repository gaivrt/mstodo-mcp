"""complete_tasks through the real server: tasks completed and reopened, many in one call."""

import pytest
from fake_graph import FakeGraph
from server_harness import (
    NOW,
    TO_CHECK,
    LapsingAuth,
    breaking,
    failed,
    graph_request,
    handle_of,
    misplace,
    ok,
    one_at_a_time,
    seed,
    serve,
    task_lines,
    titles,
)

from mstodo_mcp.auth import NOT_SIGNED_IN

pytestmark = pytest.mark.anyio

DELTA = "/me/todo/lists/delta"
UNKNOWN = "{0}: Unknown task '{0}'. Run find_tasks to look it up first."
GONE = (
    "{0}: This task no longer exists (deleted or moved in another app?). "
    "Run find_tasks to look it up again."
)
UNSURE = (
    "{}: No valid answer from Microsoft Graph (ConnectError: All connection attempts failed). "
    "The task may or may not have been changed: check with get_tasks before trying again."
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
async def handles(fake, server) -> dict[str, str]:
    """The handle of every open task by title, as one find_tasks call shows them."""
    lines = task_lines(await ok(server, "find_tasks"))
    fake.requests.clear()
    return {line.split("  ")[1]: line.split("  ")[0] for line in lines}


def task_path(list_id: str, task_id: str) -> str:
    return f"/me/todo/lists/{list_id}/tasks/{task_id}"


# --- completing and reopening ------------------------------------------------------------


async def test_tasks_completed_in_one_call_move_from_the_open_view_to_the_completed_one(
    fake, ids, server, handles
):
    done = ["Call dentist", "Buy oat milk", "Prepare Q4 slides"]
    dentist, milk, slides = (handles[title] for title in done)
    text = await ok(server, "complete_tasks", tasks=[dentist, milk, slides])
    assert text.split("\n") == [
        "Completed 3 tasks.",
        "",
        f"{dentist}  Call dentist  (due Fri 2026-12-04; completed 2026-12-04; "
        "reminder 2026-12-04 15:00)  [Tasks]",
        f"{milk}  Buy oat milk  (due Sat 2026-12-05; completed 2026-12-04)  [🛒 Groceries]",
        f"{slides}  Prepare Q4 slides  (due Fri 2026-12-11; completed 2026-12-04; #Finance)"
        "  [Work]",
    ]
    for task in (ids.dentist, ids.milk, ids.slides):
        assert fake.task(task)["status"] == "completed"
    # Both views of find_tasks agree with the answer: the same lines, in the other view.
    still_open = titles(await ok(server, "find_tasks"))
    assert len(still_open) == 5 and not set(done) & set(still_open)
    completed = task_lines(await ok(server, "find_tasks", view="completed"))
    assert len(completed) == 4  # these three and the one that was completed before
    assert set(text.split("\n")[2:]) < set(completed)


async def test_reopen_marks_tasks_as_not_started_again(fake, ids, server, handles):
    flights = handle_of(await ok(server, "find_tasks", view="completed"), "Book flights")
    slides = handles["Prepare Q4 slides"]
    await ok(server, "complete_tasks", tasks=[slides])
    text = await ok(server, "complete_tasks", tasks=[flights, slides], reopen=True)
    assert text.split("\n") == [
        "Reopened 2 tasks.",
        "",
        f"{flights}  Book flights  [Tasks]",
        f"{slides}  Prepare Q4 slides  (due Fri 2026-12-11; #Finance)  [Work]",  # was in progress
    ]
    for task in (fake.task(ids.flights), fake.task(ids.slides)):
        assert task["status"] == "notStarted" and "completedDateTime" not in task
    assert task_lines(await ok(server, "find_tasks", view="completed")) == []
    assert {"Book flights", "Prepare Q4 slides"} < set(titles(await ok(server, "find_tasks")))


async def test_completing_a_completed_task_again_changes_nothing(fake, ids, server, handles):
    dentist = handles["Call dentist"]
    first = await ok(server, "complete_tasks", tasks=[dentist])
    assert await ok(server, "complete_tasks", tasks=[dentist]) == first
    assert first.split("\n")[0] == "Completed 1 task."


async def test_a_repeating_task_stays_open_and_moves_to_its_next_due_date(
    fake, ids, server, handles
):
    veg, milk = handles["Order veg box"], handles["Buy oat milk"]
    text = await ok(server, "complete_tasks", tasks=[veg, milk])
    assert text.split("\n") == [
        "Completed 2 tasks.",
        "",
        f"{veg}  Order veg box  (due Fri 2026-12-11; repeats)  [🛒 Groceries]"
        "  + completed this occurrence; next due Fri 2026-12-11",
        f"{milk}  Buy oat milk  (due Sat 2026-12-05; completed 2026-12-04)  [🛒 Groceries]",
    ]
    # The task keeps its handle; the occurrence that was done is a completed task of its own.
    assert handle_of(await ok(server, "find_tasks", list="groceries"), "Order veg box") == veg
    done = task_lines(await ok(server, "find_tasks", view="completed", list="groceries"))
    [occurrence] = [line for line in done if "  Order veg box  " in line]
    assert occurrence.split("  ")[0] != veg
    # It keeps the recurrence, as real Graph was seen to leave it: so it is shown to repeat.
    assert occurrence.endswith(
        "  Order veg box  (due Fri 2026-12-04; completed 2026-12-04; repeats)"
    )
    # Completing it once more is the next occurrence: a week further on.
    again = await ok(server, "complete_tasks", tasks=[veg])
    assert again.split("\n")[2].endswith("  + completed this occurrence; next due Fri 2026-12-18")


# --- names that do not work --------------------------------------------------------------


async def test_a_task_named_twice_is_completed_once_and_gets_one_line(fake, ids, server, handles):
    dentist, milk = handles["Call dentist"], handles["Buy oat milk"]
    text = await ok(
        server, "complete_tasks", tasks=[dentist, milk, dentist.upper(), f" {dentist} ", "zzzzz"]
    )
    lines = text.split("\n")
    assert lines[0] == "Completed 2 of 3 tasks."
    assert [line.split("  ")[0] for line in lines[2:4]] == [dentist, milk]
    assert lines[4:] == [UNKNOWN.format("zzzzz")]
    patched = [request.path for request in fake.requests if request.method == "PATCH"]
    assert sorted(patched) == sorted(
        [task_path(ids.default, ids.dentist), task_path(ids.groceries, ids.milk)]
    )


async def test_an_unknown_handle_fails_alone(fake, ids, server, handles):
    dentist = handles["Call dentist"]
    text = await ok(server, "complete_tasks", tasks=["zzzzz", dentist])
    assert text.split("\n")[:3] == ["Completed 1 of 2 tasks.", "", UNKNOWN.format("zzzzz")]
    assert text.split("\n")[3].startswith(f"{dentist}  Call dentist  (")
    assert fake.task(ids.dentist)["status"] == "completed"


async def test_when_no_task_could_be_completed_the_call_is_an_error(fake, server):
    text = await failed(server, "complete_tasks", tasks=["zzzzz", "yyyyy"])
    assert text.split("\n") == [
        "No task was completed.",
        "",
        UNKNOWN.format("zzzzz"),
        UNKNOWN.format("yyyyy"),
    ]
    text = await failed(server, "complete_tasks", tasks=["zzzzz"], reopen=True)
    assert text.split("\n") == ["No task was reopened.", "", UNKNOWN.format("zzzzz")]
    assert fake.requests == []


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        ({"tasks": []}, "at least 1 item"),
        ({"tasks": ["zzzzz"] * 51}, "at most 50 items"),
        ({"tasks": [7]}, "tasks.0\n  Input should be a valid string"),
        ({"tasks": ["zzzzz"], "reopen": "again"}, "reopen\n  Input should be a valid boolean"),
    ],
)
async def test_a_call_of_the_wrong_shape_fails_as_a_whole(fake, server, arguments, said):
    assert said in await failed(server, "complete_tasks", **arguments)
    assert fake.requests == []


# --- failures while running, and what is sent --------------------------------------------


async def test_a_task_deleted_in_the_meantime_says_so_and_its_handle_is_forgotten(
    fake, ids, server, handles
):
    dentist, passport = handles["Call dentist"], handles["Renew passport"]
    await graph_request(fake, "DELETE", task_path(ids.default, ids.passport))
    text = await ok(server, "complete_tasks", tasks=[passport, dentist])
    assert text.split("\n")[:3] == ["Completed 1 of 2 tasks.", "", GONE.format(passport)]
    text = await failed(server, "complete_tasks", tasks=[passport])
    assert text.split("\n")[2:] == [UNKNOWN.format(passport)]


async def test_a_task_that_is_no_longer_in_its_list_is_gone_as_well(
    fake, ids, server, handles, tmp_path
):
    """Real Graph answers a task addressed through a list it is not in with 400, not with 404."""
    dentist, passport = handles["Call dentist"], handles["Renew passport"]
    misplace(tmp_path, ids.work, ids.passport)
    text = await ok(server, "complete_tasks", tasks=[passport, dentist])
    assert text.split("\n")[:3] == ["Completed 1 of 2 tasks.", "", GONE.format(passport)]
    assert fake.task(ids.passport)["status"] == "notStarted"
    text = await failed(server, "complete_tasks", tasks=[passport])
    assert text.split("\n")[2:] == [UNKNOWN.format(passport)]


async def test_a_sign_in_lost_during_the_call_fails_the_tasks_it_hits_and_keeps_the_others(
    fake, ids, handles, tmp_path, monkeypatch
):
    one_at_a_time(monkeypatch)  # so that the tasks are sent in the order they are named in
    server = serve(fake, tmp_path, auth=LapsingAuth(fake, 2))  # the lists and the first task
    dentist, milk, slides = (
        handles[title] for title in ("Call dentist", "Buy oat milk", "Prepare Q4 slides")
    )
    text = await ok(server, "complete_tasks", tasks=[dentist, milk, slides])
    assert text.split("\n") == [
        "Completed 1 of 3 tasks.",
        "",
        f"{dentist}  Call dentist  (due Fri 2026-12-04; completed 2026-12-04; "
        "reminder 2026-12-04 15:00)  [Tasks]",
        f"{milk}: {NOT_SIGNED_IN}",
        f"{slides}: {NOT_SIGNED_IN}",
    ]
    statuses = [fake.task(task)["status"] for task in (ids.dentist, ids.milk, ids.slides)]
    assert statuses == ["completed", "notStarted", "inProgress"]
    assert len(fake.requests) == 2  # what the sign-in was lost for never went out


async def test_without_a_sign_in_from_the_start_the_call_fails_as_a_whole(
    fake, ids, handles, tmp_path
):
    server = serve(fake, tmp_path, auth=LapsingAuth(fake, 0))
    text = await failed(server, "complete_tasks", tasks=[handles["Call dentist"]])
    assert text.endswith(NOT_SIGNED_IN) and "No task was completed." not in text
    assert fake.requests == []


async def test_a_completion_that_graph_refuses_says_what_graph_said(fake, ids, handles, tmp_path):
    dentist = handles["Call dentist"]
    server = serve(fake, tmp_path, transport=breaking(fake, 2, status=403))  # the PATCH
    text = await failed(server, "complete_tasks", tasks=[dentist])
    assert text.split("\n") == [
        "No task was completed.",
        "",
        f"{dentist}: Graph API error 403 (Forbidden): Injected failure.",
    ]
    assert fake.task(ids.dentist)["status"] == "notStarted"


async def test_a_completion_whose_request_breaks_is_to_check_before_anything_is_sent_again(
    fake, ids, handles, tmp_path, monkeypatch
):
    """Sent again unseen, a repeating task that was completed after all would move on twice."""
    one_at_a_time(monkeypatch)  # in order: the lists, the dentist, the veg box
    server = serve(fake, tmp_path, transport=breaking(fake, 3))
    dentist, veg = handles["Call dentist"], handles["Order veg box"]
    text = await ok(server, "complete_tasks", tasks=[dentist, veg])
    assert text.split("\n") == [
        f"2 tasks: 1 completed, 1 to check. {TO_CHECK}",
        "",
        f"{dentist}  Call dentist  (due Fri 2026-12-04; completed 2026-12-04; "
        "reminder 2026-12-04 15:00)  [Tasks]",
        UNSURE.format(veg),
    ]
    alone = serve(fake, tmp_path, transport=breaking(fake, 2))  # the lists, then the task
    text = await failed(alone, "complete_tasks", tasks=[dentist], reopen=True)
    assert text.split("\n") == [f"1 task: 1 to check. {TO_CHECK}", "", UNSURE.format(dentist)]
    assert "No task was" not in text  # that is not known


async def test_each_task_is_one_patch_of_its_status_after_the_list_enumeration(
    fake, ids, server, handles
):
    dentist = handles["Call dentist"]
    await ok(server, "complete_tasks", tasks=[dentist])
    await ok(server, "complete_tasks", tasks=[dentist], reopen=True)
    path = task_path(ids.default, ids.dentist)
    assert [(request.method, request.path, request.json) for request in fake.requests] == [
        ("GET", DELTA, None),
        ("PATCH", path, {"status": "completed"}),
        ("GET", DELTA, None),
        ("PATCH", path, {"status": "notStarted"}),
    ]


async def test_tasks_are_completed_at_the_same_time_but_never_more_than_four_at_once(
    fake, server, handles
):
    fake.peak_in_flight = 0
    text = await ok(server, "complete_tasks", tasks=list(handles.values()))
    assert text.split("\n")[0] == "Completed 8 tasks."
    assert [line.split("  ")[0] for line in text.split("\n")[2:]] == list(handles.values())
    assert 1 < fake.peak_in_flight <= 4
    assert len(fake.requests) == 9
