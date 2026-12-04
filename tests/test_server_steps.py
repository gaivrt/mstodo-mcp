"""edit_steps through the real server: what it changes, what it refuses, where it stops."""

import copy

import pytest
from fake_graph import FakeGraph
from server_harness import (
    NOW,
    LapsingAuth,
    breaking,
    call,
    failed,
    graph_request,
    handle_of,
    misplace,
    ok,
    seed,
    serve,
    text_of,
    ticking,
    timing_out,
)

from mstodo_mcp.auth import NOT_SIGNED_IN

pytestmark = pytest.mark.anyio

ERROR = "Error executing tool edit_steps: "
CHANGES = "Changes, with the step numbers from before this call:"
REMOVED = "Removed (to bring one back, add it again by its text):"
STOPPED = "To finish, send the rest again, naming the steps as they are numbered now."
LOOK_FIRST = "Before sending anything again, look at the steps as they are now, below."
AS_THEY_WERE = ["", "Steps (1/2 done):", "  1. [x] Collect receipts", "  2. [ ] Fill in the form"]
GONE = (
    "{0}: This task no longer exists (deleted or moved in another app?). "
    "Run find_tasks to look it up again."
)
UNKNOWN = "{0}: Unknown task '{0}'. Run find_tasks to look it up first."
UNREACHABLE = "No valid answer from Microsoft Graph (ConnectError: All connection attempts failed)."
NO_ANSWER_504 = (
    "No valid answer from Microsoft Graph (ReadTimeout: Graph answered DELETE with 504 Gateway "
    "Timeout: the request may or may not have been carried out)."
)
NOT_READ = "The steps could not be read again: {} Check them with get_tasks."
FAILED_500 = "failed: Graph API error 500 (InternalServerError): Injected failure."


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph(now=NOW)


@pytest.fixture
async def ids(fake):
    return await seed(fake)


@pytest.fixture
def server(fake, ids, tmp_path):
    return serve(fake, tmp_path, transport=ticking(fake))  # every request takes a second


@pytest.fixture
async def expense(fake, server) -> str:
    """The handle of the task with two steps: Collect receipts (checked) and Fill in the form."""
    found = handle_of(await ok(server, "find_tasks", list="work"), "Submit expense report")
    fake.requests.clear()
    return found


def head(handle: str, tally: str) -> str:
    return f'Edited the steps of {handle} "Submit expense report": {tally}.'


def stopped(handle: str, tally: str) -> str:
    start = f'Editing the steps of {handle} "Submit expense report" stopped at a failure'
    return f"{start}: {tally}. {STOPPED}"


def unsure(handle: str, tally: str) -> str:
    """The first line when a change may or may not have been made: it does not say to send again."""
    start = f'Editing the steps of {handle} "Submit expense report" stopped at a change that'
    return f"{start} may or may not have been made: {tally}. {LOOK_FIRST}"


def names(fake: FakeGraph, task_id: str) -> list[tuple[str, bool]]:
    return [
        (step["displayName"], step["isChecked"]) for step in fake.task(task_id)["checklistItems"]
    ]


# --- edits that go through ---------------------------------------------------------------


async def test_steps_are_renamed_checked_removed_and_added_in_one_call(fake, ids, server, expense):
    receipts, form = (step["id"] for step in fake.task(ids.expense)["checklistItems"])
    text = await ok(
        server,
        "edit_steps",
        task=expense,
        add=["Attach the receipts", "Send to finance"],
        check=[2],
        rename=[{"step": "fill in the form", "name": "Fill in the online form"}],
        remove=[1],
    )
    assert text.split("\n") == [
        head(expense, "5 done"),
        "",
        CHANGES,
        'rename step 2 "Fill in the form" to "Fill in the online form": done',
        'check step 2 "Fill in the form": done',
        'remove step 1 "Collect receipts": done',
        'add "Attach the receipts": done',
        'add "Send to finance": done',
        "",
        "Steps now (1/3 done):",
        "  1. [x] Fill in the online form",
        "  2. [ ] Attach the receipts",
        "  3. [ ] Send to finance",
        "",
        REMOVED,
        "  [x] Collect receipts",
    ]
    task = f"/me/todo/lists/{ids.work}/tasks/{ids.expense}"
    steps = f"{task}/checklistItems"
    assert [(request.method, request.path, request.json) for request in fake.requests] == [
        ("GET", task, None),
        ("GET", steps, None),
        ("PATCH", f"{steps}/{form}", {"displayName": "Fill in the online form"}),
        ("PATCH", f"{steps}/{form}", {"isChecked": True}),
        ("DELETE", f"{steps}/{receipts}", None),
        ("POST", steps, {"displayName": "Attach the receipts"}),
        ("POST", steps, {"displayName": "Send to finance"}),
        ("GET", steps, None),
    ]


async def test_the_steps_are_numbered_as_get_tasks_numbers_them(fake, server, expense):
    text = await ok(server, "edit_steps", task=expense, add=["Third", "Fourth"], remove=[1])
    after = text.split("\n")
    shown = (await ok(server, "get_tasks", tasks=[expense])).split("\n")
    start = shown.index("Steps (0/3 done):")
    assert after[after.index("Steps now (0/3 done):") + 1 :][:3] == shown[start + 1 : start + 4]
    assert shown[start + 1 : start + 4] == [
        "  1. [ ] Fill in the form",
        "  2. [ ] Third",
        "  3. [ ] Fourth",
    ]


async def test_a_number_shown_by_get_tasks_names_the_same_step_in_edit_steps(fake, ids, tmp_path):
    """Steps of one second whose ids are in another order: the order Graph returns numbers them."""
    made = [fake.add_step(ids.default, ids.dentist, name) for name in "ABCDEF"]
    assert made != sorted(made) and made != sorted(made, reverse=True)
    stored = fake.task(ids.dentist)["checklistItems"]
    for step in stored[1::2]:  # some time after a step was made Graph drops the fraction
        step["createdDateTime"] = f"{step['createdDateTime'][:19]}Z"
    stored[0]["createdDateTime"] = "2026-12-04T03:00:01Z"  # nothing is made of a stamp at all
    server = serve(fake, tmp_path)  # on a clock that stands still
    handle = handle_of(await ok(server, "find_tasks", list="tasks"), "Call dentist")
    shown = (await ok(server, "get_tasks", tasks=[handle])).split("\n")
    start = shown.index("Steps (0/6 done):")
    assert shown[start + 1 : start + 7] == [
        f"  {n}. [ ] {name}" for n, name in enumerate("ABCDEF", 1)
    ]
    text = await ok(server, "edit_steps", task=handle, remove=[2], check=[5], add=["G", "H"])
    assert 'remove step 2 "B": done' in text and 'check step 5 "E": done' in text
    assert names(fake, ids.dentist) == [(name, name == "E") for name in "ACDEFGH"]
    after = text.split("\n")
    assert after[after.index("Steps now (1/7 done):") + 1 :][:7] == [
        f"  {n}. [{'x' if name == 'E' else ' '}] {name}" for n, name in enumerate("ACDEFGH", 1)
    ]


async def test_a_check_that_would_change_nothing_is_not_sent(fake, server, expense):
    text = await ok(server, "edit_steps", task=expense, check=["COLLECT RECEIPTS"], uncheck=["2"])
    assert text.split("\n") == [
        head(expense, "2 not needed"),
        "",
        CHANGES,
        'check step 1 "Collect receipts": not needed',
        'uncheck step 2 "Fill in the form": not needed',
        "",
        "Steps now (1/2 done):",
        "  1. [x] Collect receipts",
        "  2. [ ] Fill in the form",
    ]
    assert [request.method for request in fake.requests] == ["GET", "GET", "GET"]


async def test_a_removed_step_is_named_so_that_adding_its_text_brings_it_back(
    fake, ids, server, expense
):
    text = await ok(server, "edit_steps", task=expense, remove=[2, "collect receipts", 2])
    assert text.split("\n") == [
        head(expense, "2 done"),
        "",
        CHANGES,
        'remove step 2 "Fill in the form": done',
        'remove step 1 "Collect receipts": done',
        "",
        "Steps now: none.",
        "",
        REMOVED,
        "  [ ] Fill in the form",
        "  [x] Collect receipts",
    ]
    text = await ok(server, "edit_steps", task=expense, add=["Collect receipts"], check=[])
    assert text.split("\n")[-2:] == ["Steps now (0/1 done):", "  1. [ ] Collect receipts"]
    assert names(fake, ids.expense) == [("Collect receipts", False)]


async def test_a_task_without_steps_gets_its_first_ones(fake, ids, server):
    dentist = handle_of(await ok(server, "find_tasks"), "Call dentist")
    text = await ok(server, "edit_steps", task=f" {dentist.upper()} ", add=["Find the number"])
    assert text.split("\n") == [
        f'Edited the steps of {dentist} "Call dentist": 1 done.',
        "",
        CHANGES,
        'add "Find the number": done',
        "",
        "Steps now (0/1 done):",
        "  1. [ ] Find the number",
    ]


# --- calls that are refused as a whole ---------------------------------------------------


@pytest.mark.parametrize(
    ("asked", "why"),
    [
        ({"check": [5]}, "There is no step 5: this task has 2 steps."),
        ({"remove": ["Pay"]}, 'No step has the text "Pay": this task has 2 steps.'),
        (
            {"add": ["Pay"], "check": [2], "uncheck": ["2"]},
            'Step 2 "Fill in the form" is in both check and uncheck.',
        ),
        (
            {"remove": [1], "rename": [{"step": 1, "name": "Scan receipts"}]},
            'Step 1 "Collect receipts" is in remove and also in rename: '
            "a step that is removed cannot be changed in the same call.",
        ),
        (
            {"rename": [{"step": 1, "name": "A"}, {"step": "collect receipts", "name": "B"}]},
            'Step 1 "Collect receipts" is renamed twice.',
        ),
        (
            {"rename": [{"step": 1, "name": " "}], "remove": [2]},
            'The new text for step 1 "Collect receipts" is empty.',
        ),
        ({"add": ["Pay", ""], "remove": [2]}, "A step to add has no text."),
    ],
)
async def test_a_call_that_cannot_be_carried_out_as_a_whole_changes_nothing(
    fake, ids, server, expense, asked, why
):
    before = copy.deepcopy(fake.task(ids.expense)["checklistItems"])
    text = await failed(server, "edit_steps", task=expense, **asked)
    assert text.split("\n") == [f"{ERROR}{why} Nothing was changed.", *AS_THEY_WERE]
    assert [request.method for request in fake.requests] == ["GET", "GET"]
    assert fake.task(ids.expense)["checklistItems"] == before


async def test_a_text_that_two_steps_share_is_refused_with_a_request_for_the_number(
    fake, ids, server, expense
):
    fake.add_step(ids.work, ids.expense, "collect receipts")
    text = await failed(server, "edit_steps", task=expense, check=["Collect receipts"])
    assert text.split("\n") == [
        f'{ERROR}2 steps have the text "Collect receipts" (numbers 1, 3): '
        "name the one you mean by its number. Nothing was changed.",
        "",
        "Steps (1/3 done):",
        "  1. [x] Collect receipts",
        "  2. [ ] Fill in the form",
        "  3. [ ] collect receipts",
    ]
    text = await ok(server, "edit_steps", task=expense, check=[3])
    assert text.split("\n")[-1] == "  3. [x] collect receipts"


async def test_a_reference_into_a_task_without_steps_says_that_it_has_none(fake, server):
    dentist = handle_of(await ok(server, "find_tasks"), "Call dentist")
    text = await failed(server, "edit_steps", task=dentist, check=[1])
    assert text == f"{ERROR}There is no step 1: this task has no steps. Nothing was changed."


@pytest.mark.parametrize(
    "asked", [{}, dict.fromkeys(["add", "check", "uncheck", "rename", "remove"], [])]
)
async def test_a_call_that_asks_for_nothing_is_refused_before_any_request(
    fake, server, expense, asked
):
    text = await failed(server, "edit_steps", task=expense, **asked)
    assert text == (
        f"{ERROR}Nothing to do: give at least one of add, check, uncheck, rename and remove."
    )
    assert fake.requests == []


async def test_more_than_fifty_of_a_kind_and_unknown_fields_are_refused(fake, server, expense):
    text = await failed(server, "edit_steps", task=expense, add=["Pay"] * 51)
    assert "at most 50 items" in text
    renames = [{"step": 1, "name": "Scan receipts", "checked": True}]
    text = await failed(server, "edit_steps", task=expense, rename=renames)
    assert "Extra inputs are not permitted" in text
    assert fake.requests == []


async def test_a_reference_that_is_neither_a_number_nor_a_text_is_refused(
    fake, ids, server, expense
):
    text = await failed(server, "edit_steps", task=expense, remove=[True])  # true is not step 1
    assert "remove.0" in text
    assert fake.requests == [] and len(fake.task(ids.expense)["checklistItems"]) == 2


# --- tasks that are not there ------------------------------------------------------------


async def test_an_unknown_handle_is_refused_before_any_request(fake, server):
    text = await failed(server, "edit_steps", task="zzzzz", add=["Pay"])
    assert text == ERROR + UNKNOWN.format("zzzzz")
    assert fake.requests == []


async def test_a_task_that_is_gone_is_said_to_be_gone_and_its_handle_is_forgotten(
    fake, ids, server, expense
):
    await graph_request(fake, "DELETE", f"/me/todo/lists/{ids.work}/tasks/{ids.expense}")
    fake.requests.clear()
    text = await failed(server, "edit_steps", task=expense, add=["Pay"])
    assert text == ERROR + GONE.format(expense)
    assert [request.method for request in fake.requests] == ["GET"]
    assert text_of(await call(server, "get_tasks", tasks=[expense])) == UNKNOWN.format(expense)


async def test_a_task_that_was_moved_is_gone_from_where_it_was(fake, ids, server, tmp_path):
    milk = handle_of(await ok(server, "find_tasks"), "Buy oat milk")
    misplace(tmp_path, ids.default, ids.milk)  # remembered in a list that it is not in
    text = await failed(server, "edit_steps", task=milk, add=["Compare prices"])
    assert text == ERROR + GONE.format(milk)
    assert fake.task(ids.milk)["checklistItems"] == []


# --- failures while running --------------------------------------------------------------

ASKED = {
    "rename": [{"step": 2, "name": "Fill in the online form"}],
    "check": [2],
    "remove": [1],
    "add": ["Attach the receipts"],
}  # requests 1 and 2 read the task and its steps; 3 renames, 4 checks, 5 removes, 6 adds


async def test_a_failure_in_the_middle_stops_the_rest_and_says_what_was_done(
    fake, ids, tmp_path, expense
):
    server = serve(fake, tmp_path, transport=breaking(fake, 4, status=500))
    text = await ok(server, "edit_steps", task=expense, **ASKED)
    assert text.split("\n") == [
        stopped(expense, "1 done, 1 failed, 2 not attempted"),
        "",
        CHANGES,
        'rename step 2 "Fill in the form" to "Fill in the online form": done',
        f'check step 2 "Fill in the form": {FAILED_500}',
        'remove step 1 "Collect receipts": not attempted',
        'add "Attach the receipts": not attempted',
        "",
        "Steps now (1/2 done):",
        "  1. [x] Collect receipts",
        "  2. [ ] Fill in the online form",
    ]
    assert [request.method for request in fake.requests] == ["GET", "GET", "PATCH", "PATCH", "GET"]
    assert names(fake, ids.expense) == [
        ("Collect receipts", True),
        ("Fill in the online form", False),
    ]


async def test_a_check_that_needs_nothing_is_not_counted_among_what_was_left_out(
    fake, ids, tmp_path, expense
):
    server = serve(fake, tmp_path, transport=breaking(fake, 3, status=500))  # the first change
    asked = {"check": [2, 1], "add": ["Attach the receipts"]}
    text = await failed(server, "edit_steps", task=expense, **asked)
    assert text.split("\n")[:6] == [
        stopped(expense, "1 not needed, 1 failed, 1 not attempted"),
        "",
        CHANGES,
        f'check step 2 "Fill in the form": {FAILED_500}',
        'check step 1 "Collect receipts": not needed',
        'add "Attach the receipts": not attempted',
    ]


async def test_a_request_that_does_not_get_through_may_have_happened_all_the_same(
    fake, ids, tmp_path, expense
):
    server = serve(fake, tmp_path, transport=breaking(fake, 5))  # the DELETE never arrives
    text = await ok(server, "edit_steps", task=expense, **ASKED)
    assert text.split("\n") == [
        unsure(expense, "2 done, 1 may or may not have happened, 1 not attempted"),
        "",
        CHANGES,
        'rename step 2 "Fill in the form" to "Fill in the online form": done',
        'check step 2 "Fill in the form": done',
        f'remove step 1 "Collect receipts": may or may not have happened: {UNREACHABLE}',
        'add "Attach the receipts": not attempted',
        "",
        "Steps now (2/2 done):",
        "  1. [x] Collect receipts",
        "  2. [x] Fill in the online form",
    ]


async def test_a_removal_that_graph_answers_with_504_to_the_end_may_have_happened(
    fake, ids, tmp_path, expense
):
    """No try of the DELETE is answered, the first being carried out: nothing says whether."""
    server = serve(fake, tmp_path, transport=timing_out(fake, times=4))
    text = await ok(server, "edit_steps", task=expense, **ASKED)
    assert text.split("\n") == [
        unsure(expense, "2 done, 1 may or may not have happened, 1 not attempted"),
        "",
        CHANGES,
        'rename step 2 "Fill in the form" to "Fill in the online form": done',
        'check step 2 "Fill in the form": done',
        f'remove step 1 "Collect receipts": may or may not have happened: {NO_ANSWER_504}',
        'add "Attach the receipts": not attempted',
        "",
        "Steps now (1/1 done):",
        "  1. [x] Fill in the online form",
    ]
    methods = "GET GET PATCH PATCH DELETE DELETE DELETE DELETE GET".split()
    assert [request.method for request in fake.requests] == methods


async def test_a_step_that_is_not_there_to_remove_is_removed(fake, ids, tmp_path, expense):
    """Graph carried the DELETE out but answered 504: the second try finds nothing to remove."""
    server = serve(fake, tmp_path, transport=timing_out(fake))
    text = await ok(server, "edit_steps", task=expense, **ASKED)
    assert text.split("\n") == [
        head(expense, "4 done"),
        "",
        CHANGES,
        'rename step 2 "Fill in the form" to "Fill in the online form": done',
        'check step 2 "Fill in the form": done',
        'remove step 1 "Collect receipts": done',
        'add "Attach the receipts": done',
        "",
        "Steps now (1/2 done):",
        "  1. [x] Fill in the online form",
        "  2. [ ] Attach the receipts",
        "",
        REMOVED,
        "  [x] Collect receipts",
    ]
    methods = "GET GET PATCH PATCH DELETE DELETE POST GET".split()  # the DELETE went out twice
    assert [request.method for request in fake.requests] == methods


async def test_an_edit_of_which_nothing_was_done_is_an_error(fake, ids, tmp_path, expense):
    server = serve(fake, tmp_path, transport=breaking(fake, 3, status=500))
    text = await failed(server, "edit_steps", task=expense, check=[2], add=["Attach the receipts"])
    assert text.split("\n") == [
        stopped(expense, "1 failed, 1 not attempted"),
        "",
        CHANGES,
        f'check step 2 "Fill in the form": {FAILED_500}',
        'add "Attach the receipts": not attempted',
        "",
        "Steps now (1/2 done):",
        "  1. [x] Collect receipts",
        "  2. [ ] Fill in the form",
    ]


async def test_steps_that_cannot_be_read_again_are_left_to_get_tasks(fake, ids, tmp_path, expense):
    server = serve(fake, tmp_path, transport=breaking(fake, 4, 5))  # the last GET and its retry
    text = await ok(server, "edit_steps", task=expense, check=[2])
    assert text.split("\n") == [
        head(expense, "1 done"),
        "",
        CHANGES,
        'check step 2 "Fill in the form": done',
        "",
        NOT_READ.format(UNREACHABLE),
    ]
    assert names(fake, ids.expense)[1] == ("Fill in the form", True)


async def test_a_lost_sign_in_stops_the_edit_where_it_is(fake, ids, tmp_path, expense):
    server = serve(fake, tmp_path, auth=LapsingAuth(fake, 3))  # two reads and the first change
    text = await ok(server, "edit_steps", task=expense, check=[2], add=["Attach the receipts"])
    assert text.split("\n") == [
        stopped(expense, "1 done, 1 failed"),
        "",
        CHANGES,
        'check step 2 "Fill in the form": done',
        f'add "Attach the receipts": failed: {NOT_SIGNED_IN}',
        "",
        NOT_READ.format(NOT_SIGNED_IN),
    ]


async def test_a_task_that_goes_while_it_is_edited_is_said_to_be_gone(fake, ids, tmp_path, expense):
    server = serve(fake, tmp_path, transport=breaking(fake, 4, status=404))  # the last GET
    text = await ok(server, "edit_steps", task=expense, check=[2])
    assert text.split("\n")[-1] == GONE.format(expense)
    assert text_of(await call(server, "get_tasks", tasks=[expense])) == UNKNOWN.format(expense)


async def test_nothing_is_changed_when_the_steps_cannot_be_read_first(fake, ids, tmp_path, expense):
    server = serve(fake, tmp_path, transport=breaking(fake, 2, 3))  # the steps and their retry
    text = await failed(server, "edit_steps", task=expense, remove=[1, 2])
    assert text == f"{ERROR}{UNREACHABLE} Check the network connection and try again."
    assert len(fake.task(ids.expense)["checklistItems"]) == 2
