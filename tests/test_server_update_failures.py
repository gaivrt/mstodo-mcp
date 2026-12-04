"""update_tasks when something goes wrong, what it sends, and how much of it at once."""

import httpx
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
    text_of,
)

from mstodo_mcp.auth import NOT_SIGNED_IN

pytestmark = pytest.mark.anyio

DELTA = "/me/todo/lists/delta"
UNKNOWN = "{0}: Unknown task '{0}'. Run find_tasks to look it up first."
GONE = (
    "{0}: This task no longer exists (deleted or moved in another app?). "
    "Run find_tasks to look it up again."
)
TWICE = (
    "{0}: More than one item of this call names this task, so none of them was applied. "
    "Merge them into one item."
)
UNREACHABLE = "No valid answer from Microsoft Graph (ConnectError: All connection attempts failed)."
UNSURE = "The task may or may not have been changed: check with get_tasks before trying again."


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
    lines = (await ok(server, "find_tasks")).split("\n\n")[1].splitlines()
    fake.requests.clear()
    return {line.split("  ")[1]: line.split("  ")[0] for line in lines}


def sent(fake: FakeGraph) -> list[tuple[str, str]]:
    return [(request.method, request.path) for request in fake.requests]


def task_path(list_id: str, task_id: str) -> str:
    return f"/me/todo/lists/{list_id}/tasks/{task_id}"


# --- items that cannot work --------------------------------------------------------------


async def test_an_item_that_cannot_work_fails_alone_and_causes_no_request(
    fake, ids, server, handles
):
    dentist, passport = handles["Call dentist"], handles["Renew passport"]
    changes = [
        {"note": "a", "append_note": "b"},
        {},
        {"title": "  "},
        {"due": "soon"},
        {"reminder": "09:00"},
        {"repeat": "fortnightly"},
        {"due": "none", "repeat": "weekly"},
        {"title": "T" * 256},
    ]
    updates = [{"task": dentist, **change} for change in changes[:1]]
    updates += [{"task": "zzzzz", "title": "Unknown"}, {"task": passport, "importance": "high"}]
    text = await ok(server, "update_tasks", updates=updates)
    assert text.split("\n") == [
        "Updated 1 of 3 tasks.",
        "",
        f"{dentist}: note replaces the note and append_note adds to it: give only one.",
        UNKNOWN.format("zzzzz"),
        f"{passport}  Renew passport  (high)  [Tasks]",
    ]
    assert sent(fake) == [("GET", DELTA), ("PATCH", task_path(ids.default, ids.passport))]
    # Each of the other ways, alone: the call is then an error and sends nothing at all.
    fake.requests.clear()
    said = [
        "Nothing to change: give at least one field besides task.",
        "The title is blank.",
        "Invalid date 'soon'. Use YYYY-MM-DD, ",
        "Invalid date and time '09:00'. Use 'YYYY-MM-DD HH:MM', ",
        "Invalid repeat 'fortnightly'. Use daily, ",
        "A repeating task needs a due date: give due a date or leave it out.",
        "The title is 256 characters long, and To Do keeps only the first 255 (most emoji count "
        "as 2). Shorten it and put the rest in note.",
    ]
    for change, why in zip(changes[1:], said, strict=True):
        text = await failed(server, "update_tasks", updates=[{"task": dentist, **change}])
        summary, blank, line = text.split("\n")
        assert (summary, blank) == ("No task was updated.", "")
        assert line.startswith(f"{dentist}: {why}")
    assert fake.requests == []


async def test_a_task_named_by_two_items_is_not_changed_at_all(fake, ids, server, handles):
    dentist, passport = handles["Call dentist"], handles["Renew passport"]
    text = await ok(
        server,
        "update_tasks",
        updates=[
            {"task": dentist, "title": "Ring the dentist"},
            {"task": passport, "importance": "high"},
            {"task": dentist.upper(), "due": "tomorrow"},  # the same task in another spelling
        ],
    )
    assert text.split("\n") == [
        "Updated 1 of 3 tasks.",
        "",
        TWICE.format(dentist),
        f"{passport}  Renew passport  (high)  [Tasks]",
        TWICE.format(dentist),
    ]
    assert fake.task(ids.dentist)["title"] == "Call dentist"
    assert sent(fake) == [("GET", DELTA), ("PATCH", task_path(ids.default, ids.passport))]


@pytest.mark.parametrize(
    ("updates", "said"),
    [
        ([], "at least 1 item"),
        ([{"task": "zzzzz", "title": "T"}] * 51, "at most 50 items"),
        ([{"title": "No task named"}], "updates.0.task\n  Field required"),
        ([{"task": "zzzzz", "done": True}], "updates.0.done\n  Extra inputs are not permitted"),
        ([{"task": "zzzzz", "status": "done"}], "'waiting on others', 'deferred' or 'completed'"),
        ([{"task": "zzzzz", "categories": "Home"}], "updates.0.categories\n  Input should be"),
    ],
)
async def test_a_call_of_the_wrong_shape_fails_as_a_whole(fake, server, updates, said):
    assert said in await failed(server, "update_tasks", updates=updates)
    assert fake.requests == []


# --- failures while running --------------------------------------------------------------


async def test_a_task_deleted_in_the_meantime_says_so_and_its_handle_is_forgotten(
    fake, ids, server, handles
):
    dentist, passport, milk = (
        handles[title] for title in ("Call dentist", "Renew passport", "Buy oat milk")
    )
    await graph_request(fake, "DELETE", task_path(ids.default, ids.passport))
    await graph_request(fake, "DELETE", task_path(ids.groceries, ids.milk))
    text = await ok(
        server,
        "update_tasks",
        updates=[
            {"task": passport, "title": "Renew the passport"},
            {"task": dentist, "importance": "high"},
            {"task": milk, "append_note": "Two cartons."},  # found gone when it is read first
        ],
    )
    assert text.split("\n") == [
        "Updated 1 of 3 tasks.",
        "",
        GONE.format(passport),
        f"{dentist}  Call dentist  (due Fri 2026-12-04, today; high; reminder 2026-12-04 15:00)"
        "  [Tasks]",
        GONE.format(milk),
    ]
    again = [{"task": passport, "title": "Renew the passport"}, {"task": milk, "due": "today"}]
    assert (await failed(server, "update_tasks", updates=again)).split("\n")[2:] == [
        UNKNOWN.format(passport),
        UNKNOWN.format(milk),
    ]


async def test_a_task_whose_list_is_gone_is_gone_as_well(fake, ids, server, handles):
    veg = handles["Order veg box"]
    await graph_request(fake, "DELETE", f"/me/todo/lists/{ids.groceries}")
    fake.requests.clear()
    text = await failed(server, "update_tasks", updates=[{"task": veg, "importance": "high"}])
    assert text.split("\n")[2:] == [GONE.format(veg)]
    assert sent(fake) == [("GET", DELTA)]


async def test_a_task_that_is_no_longer_in_its_list_is_gone_like_a_deleted_one(
    fake, ids, server, handles, tmp_path
):
    """Real Graph answers a task addressed through a list it is not in with 400, not 404."""
    dentist, passport, milk = (
        handles[title] for title in ("Call dentist", "Renew passport", "Buy oat milk")
    )
    misplace(tmp_path, ids.work, ids.passport)
    misplace(tmp_path, ids.default, ids.milk)
    text = await ok(
        server,
        "update_tasks",
        updates=[
            {"task": passport, "title": "Renew the passport"},  # the PATCH is what finds out
            {"task": dentist, "importance": "high"},
            {"task": milk, "append_note": "Two cartons."},  # the GET before it does
        ],
    )
    assert text.split("\n") == [
        "Updated 1 of 3 tasks.",
        "",
        GONE.format(passport),
        f"{dentist}  Call dentist  (due Fri 2026-12-04, today; high; reminder 2026-12-04 15:00)"
        "  [Tasks]",
        GONE.format(milk),
    ]
    assert fake.task(ids.passport)["title"] == "Renew passport"
    again = [{"task": passport, "title": "Renew the passport"}, {"task": milk, "due": "today"}]
    assert (await failed(server, "update_tasks", updates=again)).split("\n")[2:] == [
        UNKNOWN.format(passport),
        UNKNOWN.format(milk),
    ]


async def test_a_task_that_cannot_even_be_read_first_is_gone(fake, ids, handles, tmp_path):
    """A GET has no body, so whatever 400 it gets is about the address: the task is not there."""
    milk = handles["Buy oat milk"]
    server = serve(fake, tmp_path, transport=breaking(fake, 2, status=400))  # the GET
    change = {"task": milk, "append_note": "Two cartons."}
    text = await failed(server, "update_tasks", updates=[change])
    assert text.split("\n")[2:] == [GONE.format(milk)]
    assert sent(fake) == [("GET", DELTA), ("GET", task_path(ids.groceries, ids.milk))]
    assert (await failed(server, "update_tasks", updates=[change])).split("\n")[2:] == [
        UNKNOWN.format(milk)
    ]


@pytest.mark.parametrize(("status", "code"), [(403, "Forbidden"), (400, "BadRequest")])
async def test_a_change_that_graph_refuses_says_what_graph_said(
    fake, ids, handles, tmp_path, status, code
):
    dentist = handles["Call dentist"]
    server = serve(fake, tmp_path, transport=breaking(fake, 2, status=status))  # the PATCH
    text = await failed(server, "update_tasks", updates=[{"task": dentist, "title": "Ring"}])
    assert text.split("\n") == [
        "No task was updated.",
        "",
        f"{dentist}: Graph API error {status} ({code}): Injected failure.",
    ]
    # A 400 may be about what was sent, so the task is not taken to be gone: its handle stays.
    again = await ok(server, "update_tasks", updates=[{"task": dentist, "title": "Ring"}])
    assert again.split("\n")[2].startswith(f"{dentist}  Ring  ")


@pytest.mark.parametrize(
    ("change", "nth"),
    [
        ({"title": "Ring"}, 2),  # the PATCH never arrives
        ({"append_note": "Ask for Dr. Wu."}, 3),  # the task is read, then its PATCH never arrives
    ],
)
async def test_a_change_whose_request_breaks_may_or_may_not_have_been_made(
    fake, ids, handles, tmp_path, change, nth
):
    dentist = handles["Call dentist"]
    server = serve(fake, tmp_path, transport=breaking(fake, nth))
    result = await call(server, "update_tasks", updates=[{"task": dentist, **change}])
    assert result.is_error
    assert text_of(result).split("\n") == [
        f"1 task: 1 to check. {TO_CHECK}",  # not "No task was updated.": that is not known
        "",
        f"{dentist}: {UNREACHABLE} {UNSURE}",
    ]


async def test_the_summary_counts_what_was_done_what_was_not_and_what_is_to_check(
    fake, ids, handles, tmp_path, monkeypatch
):
    """Read alone, the summary must not let the call be taken for one that is safe to repeat."""
    one_at_a_time(monkeypatch)  # in order: the lists, the dentist, the passport
    server = serve(fake, tmp_path, transport=breaking(fake, 3))
    dentist, passport = handles["Call dentist"], handles["Renew passport"]
    updates = [
        {"task": dentist, "importance": "high"},
        {"task": "zzzzz", "title": "Unknown"},
        {"task": passport, "title": "Renew the passport"},
    ]
    text = await ok(server, "update_tasks", updates=updates)
    assert text.split("\n") == [
        f"3 tasks: 1 updated, 1 not updated, 1 to check. {TO_CHECK}",
        "",
        f"{dentist}  Call dentist  (due Fri 2026-12-04, today; high; reminder 2026-12-04 15:00)"
        "  [Tasks]",
        UNKNOWN.format("zzzzz"),
        f"{passport}: {UNREACHABLE} {UNSURE}",
    ]


@pytest.mark.parametrize(
    "change", [{"append_note": "Ask for Dr. Wu."}, {"due": "none"}, {"repeat": "weekly"}]
)
async def test_a_task_that_could_not_be_read_first_was_not_changed(
    fake, ids, handles, tmp_path, change
):
    """Nothing was sent that changes the task, so there is nothing to be unsure about."""
    dentist = handles["Call dentist"]
    before = dict(fake.task(ids.dentist))
    server = serve(fake, tmp_path, transport=breaking(fake, 2, 3))  # both tries of the GET
    result = await call(server, "update_tasks", updates=[{"task": dentist, **change}])
    assert result.is_error
    assert text_of(result).split("\n") == [
        "No task was updated.",
        "",
        f"{dentist}: {UNREACHABLE} The task was not changed: it is safe to try again.",
    ]
    assert sent(fake) == [("GET", DELTA)]  # no try of the GET arrived, and no PATCH followed
    assert fake.task(ids.dentist) == before


@pytest.mark.parametrize(
    ("requests", "updated", "failing"),
    [
        (4, 2, ["Buy oat milk"]),  # lost between the read of the milk and its change
        (2, 1, ["Buy oat milk", "Renew passport"]),  # lost after the first change
    ],
)
async def test_a_sign_in_lost_during_the_call_fails_the_items_it_hits_and_keeps_the_others(
    fake, ids, handles, tmp_path, monkeypatch, requests, updated, failing
):
    # In order: the lists, the dentist, the read of the milk, the passport, the milk.
    one_at_a_time(monkeypatch)
    server = serve(fake, tmp_path, auth=LapsingAuth(fake, requests))
    updates = [
        {"task": handles["Call dentist"], "importance": "high"},
        {"task": handles["Buy oat milk"], "append_note": "Two cartons."},
        {"task": handles["Renew passport"], "title": "Renew the passport"},
    ]
    done = {
        "Call dentist": "Call dentist  (due Fri 2026-12-04, today; high; "
        "reminder 2026-12-04 15:00)  [Tasks]",
        "Renew passport": "Renew the passport  (low)  [Tasks]",
    }
    text = await ok(server, "update_tasks", updates=updates)
    assert text.split("\n") == [
        f"Updated {updated} of 3 tasks.",
        "",
        *(
            f"{handles[title]}: {NOT_SIGNED_IN}"
            if title in failing
            else f"{handles[title]}  {done[title]}"
            for title in ("Call dentist", "Buy oat milk", "Renew passport")
        ),
    ]
    assert fake.task(ids.milk)["body"]["content"] == ""
    assert len(fake.requests) == requests  # what the sign-in was lost for never went out


async def test_without_a_sign_in_from_the_start_the_call_fails_as_a_whole(
    fake, ids, handles, tmp_path
):
    server = serve(fake, tmp_path, auth=LapsingAuth(fake, 0))
    change = {"task": handles["Call dentist"], "title": "Ring"}
    text = await failed(server, "update_tasks", updates=[change])
    assert text.endswith(NOT_SIGNED_IN) and "No task was updated." not in text
    assert fake.requests == []


async def test_when_the_lists_cannot_be_read_the_call_fails_before_any_change(
    fake, ids, handles, tmp_path
):
    server = serve(fake, tmp_path, transport=breaking(fake, 1, status=403))
    change = {"task": handles["Call dentist"], "title": "Ring"}
    text = await failed(server, "update_tasks", updates=[change])
    assert text.endswith("Graph API error 403 (Forbidden): Injected failure.")
    assert sent(fake) == [("GET", DELTA)]


# --- what is sent ------------------------------------------------------------------------


async def test_a_plain_update_is_one_patch_after_the_list_enumeration(fake, ids, server, handles):
    change = {
        "title": "Ring the dentist",
        "reminder": "none",
        "importance": "low",
        "categories": [],
        "status": "deferred",
    }
    await ok(server, "update_tasks", updates=[{"task": handles["Call dentist"], **change}])
    assert [(request.method, request.path, request.json) for request in fake.requests] == [
        ("GET", DELTA, None),
        (
            "PATCH",
            task_path(ids.default, ids.dentist),
            {
                "title": "Ring the dentist",
                "isReminderOn": False,
                "reminderDateTime": None,
                "importance": "low",
                "categories": [],
                "status": "deferred",
            },
        ),
    ]


@pytest.mark.parametrize(
    "change",
    [{"note": "N"}, {"append_note": "more"}, {"repeat": "daily"}, {"due": "none"}, {"due": "+3d"}],
)
async def test_a_task_is_read_first_only_where_the_change_depends_on_it(
    fake, ids, server, handles, change
):
    await ok(server, "update_tasks", updates=[{"task": handles["Buy oat milk"], **change}])
    path = task_path(ids.groceries, ids.milk)
    assert sent(fake) == [("GET", DELTA), ("GET", path), ("PATCH", path)]


async def test_updates_overlap_but_never_more_than_four_at_once(fake, server, handles):
    fake.peak_in_flight = 0
    updates = [{"task": handle, "importance": "high"} for handle in handles.values()]
    text = await ok(server, "update_tasks", updates=updates)
    assert text.split("\n")[0] == "Updated 8 tasks."
    assert [line.split("  ")[0] for line in text.split("\n")[2:]] == list(handles.values())
    assert 1 < fake.peak_in_flight <= 4
    assert sent(fake)[0] == ("GET", DELTA) and len(fake.requests) == 9


# --- an answer that says nothing of the change -------------------------------------------


@pytest.mark.parametrize(
    ("reply", "cause"),
    [
        (  # a proxy's page in place of Graph's answer
            httpx.Response(200, text="<html>Bad gateway</html>"),
            "RemoteProtocolError: the answer to PATCH (HTTP 200) was not JSON",
        ),
        (  # the gateway gave up waiting for Graph, which may have gone on with the change
            httpx.Response(504, headers={"Retry-After": "0"}),
            "ReadTimeout: Graph answered PATCH with 504 Gateway Timeout: "
            "the request may or may not have been carried out",
        ),
    ],
)
async def test_a_change_whose_answer_says_nothing_of_it_may_or_may_not_have_been_made(
    fake, ids, tmp_path, handles, reply, cause
):
    async def handle(request: httpx.Request) -> httpx.Response:
        response = await fake.transport.handle_async_request(request)
        return reply if request.method == "PATCH" else response  # the change did arrive

    server = serve(fake, tmp_path, transport=httpx.MockTransport(handle))
    dentist = handles["Call dentist"]
    text = await failed(server, "update_tasks", updates=[{"task": dentist, "importance": "high"}])
    assert text.split("\n") == [
        f"1 task: 1 to check. {TO_CHECK}",
        "",
        f"{dentist}: No valid answer from Microsoft Graph ({cause}). {UNSURE}",
    ]
    assert [request.method for request in fake.requests] == ["GET", "PATCH"]  # not sent again
    assert fake.task(ids.dentist)["importance"] == "high"
