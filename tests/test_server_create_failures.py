"""create_tasks when something goes wrong: an item fails alone and says what to do next."""

import pytest
from fake_graph import FakeGraph
from server_harness import (
    NOW,
    TO_CHECK,
    LapsingAuth,
    breaking,
    call,
    failed,
    ok,
    seed,
    serve,
    text_of,
)

from mstodo_mcp.auth import NOT_SIGNED_IN

pytestmark = pytest.mark.anyio

DELTA = "/me/todo/lists/delta"
REFUSED = "Graph API error 500 (InternalServerError): Injected failure."
UNREACHABLE = "No valid answer from Microsoft Graph (ConnectError: All connection attempts failed)."
TRIP = {"title": "Trip", "steps": ["Pack", "Lock up", "Leave"]}


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph(now=NOW)


@pytest.fixture
async def ids(fake):
    return await seed(fake)


@pytest.fixture
def server(fake, ids, tmp_path):
    return serve(fake, tmp_path)


def sent(fake: FakeGraph) -> list[tuple[str, str]]:
    return [(request.method, request.path) for request in fake.requests]


def step_names(fake: FakeGraph, list_id: str, title: str) -> list[str]:
    [task] = [task for task in fake.tasks_in(list_id) if task["title"] == title]
    return [step["displayName"] for step in task["checklistItems"]]


async def test_an_item_that_cannot_work_fails_alone_and_causes_no_request(fake, ids, server):
    text = await ok(
        server,
        "create_tasks",
        tasks=[
            {"title": " \t"},
            {"title": "A", "list": "Nowhere"},
            {"title": "B", "due": "soon"},
            {"title": "C", "reminder": "tomorrow"},
            {"title": "D", "repeat": "sometimes"},
            {"title": "E", "steps": ["Pack", " "]},
            {"title": "Fine"},
        ],
    )
    summary, blank, *lines = text.splitlines()
    assert (summary, blank) == ("Created 1 of 7 tasks.", "")
    assert lines[0] == '#1 "" was not created: The title is blank.'
    assert lines[1] == (
        '#2 "A" was not created: No list matches "Nowhere". '
        "Lists: Tasks, Work, 🛒 Groceries, Flagged Emails, Team board."
    )
    assert lines[2].startswith("#3 \"B\" was not created: Invalid date 'soon'. Use YYYY-MM-DD, ")
    assert lines[3].startswith(
        "#4 \"C\" was not created: Invalid date and time 'tomorrow'. Use 'YYYY-MM-DD HH:MM', "
    )
    assert lines[4].startswith("#5 \"D\" was not created: Invalid repeat 'sometimes'. Use daily, ")
    assert lines[5] == '#6 "E" was not created: Step 2 is blank.'
    assert lines[6].endswith("  Fine  [Tasks]") and len(lines) == 7
    assert sent(fake) == [("GET", DELTA), ("POST", f"/me/todo/lists/{ids.default}/tasks")]


async def test_a_title_longer_than_to_do_keeps_is_not_sent_to_be_cut_off(fake, ids, server):
    long, kept = ("Quarterly report " * 18).strip(), "T" * 255
    text = await ok(server, "create_tasks", tasks=[{"title": long}, {"title": kept}])
    summary, _, first, second = text.splitlines()
    assert summary == "Created 1 of 2 tasks."
    assert first == (  # the line names the item, it does not give the title back
        '#1 "Quarterly report Quarterly report Quarterly report Quarterly…" was not created: '
        "The title is 305 characters long, and To Do keeps only the first 255 "
        "(most emoji count as 2). Shorten it and put the rest in note."
    )
    assert second.endswith(f"  {kept}  [Tasks]")
    assert [task["title"] for task in fake.tasks_in(ids.default)][-1] == kept
    assert sent(fake) == [("GET", DELTA), ("POST", f"/me/todo/lists/{ids.default}/tasks")]


async def test_a_task_that_graph_refuses_does_not_stop_the_others(fake, ids, tmp_path):
    # Request 1 enumerates the lists, 2 creates A, 3 is the one for B.
    server = serve(fake, tmp_path, transport=breaking(fake, 3, status=500))
    text = await ok(server, "create_tasks", tasks=[{"title": "A"}, {"title": "B"}, {"title": "C"}])
    summary, _, first, second, third = text.splitlines()
    assert summary == "Created 2 of 3 tasks."
    assert first.endswith("  A  [Tasks]") and third.endswith("  C  [Tasks]")
    assert second == f'#2 "B" was not created: {REFUSED}'
    assert [task["title"] for task in fake.tasks_in(ids.default)][-2:] == ["A", "C"]


async def test_a_step_that_fails_leaves_the_task_created_and_its_later_steps_out(
    fake, ids, tmp_path
):
    # Request 2 creates the task, 3 adds its first step, 4 is the one for the second step.
    server = serve(fake, tmp_path, transport=breaking(fake, 4, status=500))
    text = await ok(server, "create_tasks", tasks=[TRIP, {"title": "After"}])
    summary, _, trip, after = text.splitlines()
    assert summary == "Created 2 tasks."
    assert trip.split("  ", 1)[1] == f"Trip  [Tasks]  + 1 of 3 steps (step 2 failed: {REFUSED})"
    assert after.endswith("  After  [Tasks]")
    assert step_names(fake, ids.default, "Trip") == ["Pack"]
    asked = [request.json for request in fake.requests if request.path.endswith("checklistItems")]
    assert asked == [{"displayName": "Pack"}, {"displayName": "Lock up"}]  # the third: never


async def test_after_a_network_failure_nothing_more_is_sent(fake, ids, tmp_path):
    server = serve(fake, tmp_path, transport=breaking(fake, 3))  # the request for B breaks
    tasks = [{"title": "A"}, {"title": "B"}, {"title": "C"}, {"title": "D", "due": "soon"}]
    text = await ok(server, "create_tasks", tasks=tasks)
    summary, _, first, second, third, fourth = text.splitlines()
    assert summary == f"4 tasks: 1 created, 2 not created, 1 to check. {TO_CHECK}"
    assert first.endswith("  A  [Tasks]")
    assert second == (
        f'#2 "B" may or may not have been created: {UNREACHABLE} '
        "Check with find_tasks before creating it again."
    )
    assert (third, fourth) == ('#3 "C" was not attempted.', '#4 "D" was not attempted.')
    assert sent(fake) == [("GET", DELTA), ("POST", f"/me/todo/lists/{ids.default}/tasks")]


async def test_a_network_failure_on_a_step_ends_the_call_as_well(fake, ids, tmp_path):
    server = serve(fake, tmp_path, transport=breaking(fake, 4))  # the second step breaks
    text = await ok(server, "create_tasks", tasks=[TRIP, {"title": "After"}])
    summary, _, trip, after = text.splitlines()
    assert summary == "Created 1 of 2 tasks."
    assert trip.split("  ", 1)[1] == (
        f"Trip  [Tasks]  + 1 of 3 steps (step 2 may or may not have been added: {UNREACHABLE})"
    )
    assert after == '#2 "After" was not attempted.'
    assert step_names(fake, ids.default, "Trip") == ["Pack"]
    assert len(fake.requests) == 3  # the lists, the task and its first step


async def test_a_sign_in_lost_during_the_call_keeps_what_was_created_and_sends_nothing_more(
    fake, ids, tmp_path
):
    server = serve(fake, tmp_path, auth=LapsingAuth(fake, 2))  # enough for the lists and for A
    text = await ok(server, "create_tasks", tasks=[{"title": "A"}, {"title": "B"}, {"title": "C"}])
    summary, _, first, second, third = text.splitlines()
    assert summary == "Created 1 of 3 tasks."
    assert first.endswith("  A  [Tasks]")
    assert second == f'#2 "B" was not created: {NOT_SIGNED_IN}'
    assert third == '#3 "C" was not attempted.'
    assert [task["title"] for task in fake.tasks_in(ids.default)][-1] == "A"
    assert sent(fake) == [("GET", DELTA), ("POST", f"/me/todo/lists/{ids.default}/tasks")]


async def test_a_sign_in_lost_on_a_step_leaves_the_task_created_and_ends_the_call(
    fake, ids, tmp_path
):
    server = serve(fake, tmp_path, auth=LapsingAuth(fake, 3))  # the lists, the task, its first step
    text = await ok(server, "create_tasks", tasks=[TRIP, {"title": "After"}])
    summary, _, trip, after = text.splitlines()
    assert summary == "Created 1 of 2 tasks."
    assert trip.split("  ", 1)[1] == (
        f"Trip  [Tasks]  + 1 of 3 steps (step 2 failed: {NOT_SIGNED_IN})"
    )
    assert after == '#2 "After" was not attempted.'
    assert step_names(fake, ids.default, "Trip") == ["Pack"]
    assert len(fake.requests) == 3


async def test_a_sign_in_lost_before_the_first_task_is_reported_for_that_task(fake, ids, tmp_path):
    server = serve(fake, tmp_path, auth=LapsingAuth(fake, 1))  # enough for the lists alone
    text = await failed(server, "create_tasks", tasks=[{"title": "A"}, {"title": "B"}])
    assert text.splitlines() == [
        "No task was created.",
        "",
        f'#1 "A" was not created: {NOT_SIGNED_IN}',
        '#2 "B" was not attempted.',
    ]
    assert sent(fake) == [("GET", DELTA)]


async def test_without_a_sign_in_from_the_start_the_call_fails_as_a_whole(fake, ids, tmp_path):
    server = serve(fake, tmp_path, auth=LapsingAuth(fake, 0))
    text = await failed(server, "create_tasks", tasks=[{"title": "A"}])
    assert text.endswith(NOT_SIGNED_IN) and "No task was created." not in text
    assert fake.requests == []


async def test_when_no_task_is_created_the_result_is_an_error(fake, ids, server):
    result = await call(
        server, "create_tasks", tasks=[{"title": " "}, {"title": "X", "due": "never"}]
    )
    assert result.is_error
    summary, blank, first, second = text_of(result).splitlines()
    assert (summary, blank) == ("No task was created.", "")
    assert first == '#1 "" was not created: The title is blank.'
    assert second.startswith("#2 \"X\" was not created: Invalid date 'never'.")
    assert sent(fake) == [("GET", DELTA)]


async def test_a_call_that_cannot_reach_graph_at_all_is_an_error(fake, ids, tmp_path):
    server = serve(fake, tmp_path, transport=breaking(fake, 2))  # the first task breaks
    result = await call(server, "create_tasks", tasks=[{"title": "A"}, {"title": "B"}])
    assert result.is_error
    summary, _, first, second = text_of(result).splitlines()
    # Not "No task was created.": the first one may have been.
    assert summary == f"2 tasks: 1 not created, 1 to check. {TO_CHECK}"
    assert first.startswith(f'#1 "A" may or may not have been created: {UNREACHABLE}')
    assert second == '#2 "B" was not attempted.'
