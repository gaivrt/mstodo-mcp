"""get_tasks, handles, failures and the tool listing through the real server."""

import httpx
import pytest
from fake_graph import FakeGraph
from mcp import Client
from server_harness import (
    EXPENSE_NOTE,
    NOW,
    LapsingAuth,
    at,
    breaking,
    failed,
    graph_request,
    handle_of,
    misplace,
    ok,
    seed,
    serve,
)

from mstodo_mcp.auth import NOT_SIGNED_IN, NotSignedIn

pytestmark = pytest.mark.anyio

UNKNOWN = "{0}: Unknown task '{0}'. Run find_tasks to look it up first."
GONE = (
    "{0}: This task no longer exists (deleted or moved in another app?). "
    "Run find_tasks to look it up again."
)
RULE = "\n\n---\n\n"  # what get_tasks puts between two tasks
SIGN_IN = "Not signed in. Run `mstodo-mcp login` in a terminal."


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
async def handles(server) -> dict[str, str]:
    """The handle of every open task by title, as one find_tasks call shows them."""
    lines = (await ok(server, "find_tasks")).split("\n\n")[1].splitlines()
    return {line.split("  ")[1]: line.split("  ")[0] for line in lines}


class SignedOut:
    def token(self, force_refresh: bool = False) -> str:
        raise NotSignedIn(SIGN_IN)


# --- get_tasks ---------------------------------------------------------------------------


async def test_get_tasks_shows_everything_about_a_task(fake, ids, server, handles):
    handle = handles["Submit expense report"]
    fake.requests.clear()
    assert await ok(server, "get_tasks", tasks=[handle]) == "\n".join(
        [
            f"{handle}  Submit expense report",
            "List: Work",
            "Status: not started",
            "Due: Wed 2026-12-02 (overdue 2d)",
            "Reminder: 2026-12-02 09:00",
            "Importance: high",
            "Repeats: every week on Mon, Wed",
            "Categories: Finance, Urgent",
            "Created: 2026-11-20 14:03 · Modified: 2026-12-01 09:12",
            "Steps (1/2 done):",
            "  1. [x] Collect receipts",
            "  2. [ ] Fill in the form",
            "Links:",
            "  - Expense portal: https://example.com/expenses",
            "Attachments:",
            "  - receipt.pdf (application/pdf, 120 KB)",
            "Note:",
            *EXPENSE_NOTE.splitlines(),
        ]
    )
    task = f"/me/todo/lists/{ids.work}/tasks/{ids.expense}"
    children = [f"{task}/{kind}" for kind in ("checklistItems", "linkedResources", "attachments")]
    assert sorted(record.path for record in fake.requests) == sorted(
        ["/me/todo/lists/delta", task, *children]
    )


async def test_a_long_note_comes_back_complete(fake, ids, server):
    note = "\n".join(f"{n:03} " + "abcdefghij" * 4 + "klmno" for n in range(100)) + "!"
    assert len(note) == 5000
    fake.add_task(ids.work, "Long read", body={"content": note, "contentType": "text"})
    listing = await ok(server, "find_tasks", query="long read")
    text = await ok(server, "get_tasks", tasks=[handle_of(listing, "Long read")])
    stamps = "Created: 2026-12-04 11:00 · Modified: 2026-12-04 11:00"
    assert text.endswith(f"\nStatus: not started\n{stamps}\nNote:\n{note}")


async def test_steps_are_numbered_in_the_order_graph_returns_them(fake, ids, server, handles):
    """Whatever their stamps say: real Graph was seen to change those after a step was made."""
    for name, created in (("first", "12-03"), ("second", "12-01"), ("third", "12-02")):
        fake.now = at(f"2026-{created} 10:00")
        fake.add_step(ids.default, ids.dentist, name, checked=name == "second")
    fake.now = NOW
    text = await ok(server, "get_tasks", tasks=[handles["Call dentist"]])
    assert text.splitlines()[-4:] == [
        "Steps (1/3 done):",
        "  1. [ ] first",
        "  2. [x] second",
        "  3. [ ] third",
    ]


async def test_several_tasks_come_back_as_blocks_in_the_order_asked(server, handles):
    done = handle_of(await ok(server, "find_tasks", view="completed"), "Book flights")
    text = await ok(server, "get_tasks", tasks=[done, handles["Re: contract renewal"]])
    flights, contract = text.split(RULE)
    assert flights.splitlines() == [
        f"{done}  Book flights",
        "List: Tasks",
        "Status: completed 2026-12-03",
        "Created: 2026-12-03 18:30 · Modified: 2026-12-03 18:30",
    ]
    assert contract.splitlines()[:2] == [
        f"{handles['Re: contract renewal']}  Re: contract renewal",
        "List: Flagged Emails",
    ]
    assert contract.endswith("Note:\nPlease sign & return by Friday.")  # the html body as text


async def test_a_task_is_named_by_handle_in_any_case_or_by_its_graph_id(ids, server, handles):
    handle = handles["Call dentist"]
    block = await ok(server, "get_tasks", tasks=[handle])
    assert block.startswith(f"{handle}  Call dentist\nList: Tasks\n")
    assert await ok(server, "get_tasks", tasks=[handle.upper()]) == block
    assert await ok(server, "get_tasks", tasks=[ids.dentist]) == block


async def test_some_failures_are_reported_in_place_and_all_failures_are_an_error(
    fake, ids, server, handles
):
    dentist, passport = handles["Call dentist"], handles["Renew passport"]
    await graph_request(fake, "DELETE", f"/me/todo/lists/{ids.default}/tasks/{ids.passport}")
    mixed = (await ok(server, "get_tasks", tasks=["zzzzz", dentist, passport])).split(RULE)
    assert mixed[0] == UNKNOWN.format("zzzzz")
    assert mixed[1].startswith(f"{dentist}  Call dentist\n")
    assert mixed[2] == GONE.format(passport)
    # The handle of the deleted task is forgotten, so now nothing asked for can be shown.
    nothing = await failed(server, "get_tasks", tasks=["zzzzz", passport])
    assert nothing == UNKNOWN.format("zzzzz") + RULE + UNKNOWN.format(passport)


async def test_a_task_that_is_no_longer_in_its_list_is_gone_and_the_others_are_shown(
    fake, ids, server, handles, tmp_path
):
    """Real Graph answers a task addressed through a list it is not in with 400, not with 404."""
    dentist, passport = handles["Call dentist"], handles["Renew passport"]
    misplace(tmp_path, ids.work, ids.passport)
    shown = (await ok(server, "get_tasks", tasks=[passport, dentist])).split(RULE)
    assert shown[0] == GONE.format(passport)
    assert shown[1].startswith(f"{dentist}  Call dentist\n")
    assert await failed(server, "get_tasks", tasks=[passport]) == UNKNOWN.format(passport)


async def test_a_task_whose_address_graph_calls_invalid_is_gone(fake, ids, handles, tmp_path):
    """An id that is not one gets a 400 too, and a GET has nothing but its address to be wrong."""
    passport = handles["Renew passport"]
    server = serve(fake, tmp_path, transport=breaking(fake, 2, status=400))  # the GET of the task
    assert await failed(server, "get_tasks", tasks=[passport]) == GONE.format(passport)
    assert await failed(server, "get_tasks", tasks=[passport]) == UNKNOWN.format(passport)


@pytest.mark.parametrize(
    ("status", "code", "said"),
    [
        (500, "InternalServerError", "Injected failure."),
        (403, "ErrorAccessDenied", "Access is denied."),
        (429, "TooManyRequests", "Throttled by Microsoft Graph; gave up after 4 attempts. "),
    ],
)
async def test_a_graph_error_for_one_task_is_the_line_of_that_task(
    fake, ids, handles, tmp_path, status, code, said
):
    """Not one that means the task is gone: the others are shown and the handle goes on working."""
    dentist, passport = handles["Call dentist"], handles["Renew passport"]

    async def failing(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(f"/tasks/{ids.dentist}"):
            error = {"code": code, "message": said}
            return httpx.Response(status, json={"error": error}, headers={"Retry-After": "0"})
        return await fake.transport.handle_async_request(request)

    server = serve(fake, tmp_path, transport=httpx.MockTransport(failing))
    first, second = (await ok(server, "get_tasks", tasks=[dentist, passport])).split(RULE)
    assert first.startswith(f"{dentist}: Graph API error {status} ({code}): {said}")
    assert second.startswith(f"{passport}  Renew passport\n")
    # Asked for alone it is all there is to say, and that is an error.
    assert await failed(server, "get_tasks", tasks=[dentist]) == first
    block = await ok(serve(fake, tmp_path), "get_tasks", tasks=[dentist])  # once Graph answers
    assert block.startswith(f"{dentist}  Call dentist\n")


async def test_a_lost_sign_in_or_a_broken_connection_still_ends_get_tasks(
    fake, ids, handles, tmp_path
):
    asked = {"tasks": [handles["Renew passport"], handles["Call dentist"]]}

    async def cut_off(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(f"/tasks/{ids.dentist}"):
            raise httpx.ConnectError("All connection attempts failed", request=request)
        return await fake.transport.handle_async_request(request)

    offline = serve(fake, tmp_path, transport=httpx.MockTransport(cut_off))
    assert (await failed(offline, "get_tasks", **asked)).endswith(
        "No valid answer from Microsoft Graph (ConnectError: All connection attempts failed). "
        "Check the network connection and try again."
    )
    lapsing = serve(fake, tmp_path, auth=LapsingAuth(fake, 1))  # a token for the lists, then none
    assert (await failed(lapsing, "get_tasks", **asked)).endswith(NOT_SIGNED_IN)
    block = await ok(serve(fake, tmp_path), "get_tasks", **asked)  # both handles are still known
    assert "  Renew passport\n" in block and "  Call dentist\n" in block


@pytest.mark.parametrize(
    ("tasks", "accepted"), [([], "at least 1 item"), (["zzzzz"] * 51, "at most 50 items")]
)
async def test_get_tasks_takes_one_to_fifty_references(fake, server, tasks, accepted):
    assert accepted in await failed(server, "get_tasks", tasks=tasks)
    assert fake.requests == []


# --- handles -----------------------------------------------------------------------------


async def test_handles_stay_the_same_across_calls_views_and_servers(fake, server, tmp_path):
    first = await ok(server, "find_tasks")
    assert await ok(server, "find_tasks") == first
    handle = handle_of(first, "Call dentist")
    assert handle_of(await ok(server, "find_tasks", view="today"), "Call dentist") == handle
    assert handle_of(await ok(server, "find_tasks", list="tasks"), "Call dentist") == handle
    restarted = serve(fake, tmp_path)  # a second server on the same data directory
    block = await ok(restarted, "get_tasks", tasks=[handle])  # before it has listed anything
    assert block.startswith(f"{handle}  Call dentist\n")
    assert await ok(restarted, "find_tasks") == first


# --- failures an agent can act on --------------------------------------------------------


async def test_not_signed_in_is_an_error_that_says_how_to_sign_in(fake, server, handles, tmp_path):
    fake.requests.clear()
    signed_out = serve(fake, tmp_path, auth=SignedOut())
    known = {"tasks": [handles["Call dentist"]]}
    for tool, arguments in (("list_lists", {}), ("find_tasks", {}), ("get_tasks", known)):
        assert (await failed(signed_out, tool, **arguments)).endswith(SIGN_IN)
    assert fake.requests == []


async def test_a_graph_error_is_reported_with_its_status_and_message(fake, server):
    fake.fail_next(403)
    text = await failed(server, "find_tasks")
    assert text.endswith("Graph API error 403 (Forbidden): Injected failure.")
    assert (await ok(server, "find_tasks")).splitlines()[1] == '8 tasks, view "open".'


async def test_a_network_error_says_that_graph_could_not_be_reached(fake, ids, tmp_path):
    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("All connection attempts failed", request=request)

    offline = serve(fake, tmp_path, transport=httpx.MockTransport(unreachable))
    for tool in ("list_lists", "find_tasks"):
        assert (await failed(offline, tool)).endswith(
            "No valid answer from Microsoft Graph (ConnectError: All connection attempts failed). "
            "Check the network connection and try again."
        )


# --- what the server tells a client about itself -----------------------------------------


async def test_the_read_tools_are_listed_as_read_only_with_described_parameters(server):
    async with Client(server) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    for tool in (tools[name] for name in ("list_lists", "find_tasks", "get_tasks")):
        assert tool.title and len(tool.description) > 40
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.open_world_hint is False
        assert tool.output_schema is None
        for name, schema in tool.input_schema.get("properties", {}).items():
            assert schema.get("description"), f"{tool.name}.{name} is not described"
    find_tasks = tools["find_tasks"].input_schema
    assert list(find_tasks["properties"]) == [
        "view",
        "list",
        "query",
        "category",
        "days",
        "limit",
        "cursor",
    ]
    assert not find_tasks.get("required")
    assert find_tasks["properties"]["view"]["enum"] == [
        "open",
        "today",
        "overdue",
        "upcoming",
        "important",
        "completed",
    ]
    assert tools["get_tasks"].input_schema["required"] == ["tasks"]
    # No answer ever shows the Graph id of a task, so the description does not offer it.
    assert "Graph" not in tools["get_tasks"].input_schema["properties"]["tasks"]["description"]
    assert not tools["list_lists"].input_schema.get("properties")
