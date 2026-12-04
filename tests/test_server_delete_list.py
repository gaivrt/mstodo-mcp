"""delete_list through the real server: what it never deletes, what it wants force for."""

import httpx
import pytest
from fake_graph import FakeGraph
from server_harness import (
    NOW,
    breaking,
    call,
    failed,
    handle_of,
    ok,
    seed,
    serve,
    text_of,
    timing_out,
    titles,
)

pytestmark = pytest.mark.anyio

DELTA = "/me/todo/lists/delta"
LISTS = "/me/todo/lists"
HELD = "it holds {} (open or completed), which would be deleted with it"
SHARED = "it is shared, so it would be gone for the people it is shared with too"
FORCE = "To delete it anyway, call delete_list again with force=true."
WITH_TASKS = "; handles of tasks that were in it no longer work."
WAS_SHARED = " It was shared: the people it was shared with no longer have it either."
UNREACHABLE = "No valid answer from Microsoft Graph (ConnectError: All connection attempts failed)."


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
    """What was asked of Graph apart from the lists, which take a request per five of them."""
    return [(request.method, request.path) for request in fake.requests if request.path != DELTA]


# --- a list that may go ------------------------------------------------------------------


async def test_an_empty_list_is_deleted_and_the_answer_says_that_it_was_empty(fake, server):
    errands = fake.add_list("Errands")
    text = await ok(server, "delete_list", list="errands")
    assert text == 'Deleted the list "Errands"; it was empty.'
    assert sent(fake) == [("GET", f"{LISTS}/{errands}/tasks"), ("DELETE", f"{LISTS}/{errands}")]
    assert fake.requests[-2].params == {"$top": "100"}  # one page: open and completed alike
    assert fake.list_named("Errands") is None
    assert "Errands" not in await ok(server, "list_lists")


async def test_a_list_that_holds_tasks_is_kept_unless_force_is_given(fake, ids, server):
    text = await failed(server, "delete_list", list="Work")
    assert text.endswith(f'The list "Work" was not deleted: {HELD.format("2 tasks")}. {FORCE}')
    assert sent(fake) == [("GET", f"{LISTS}/{ids.work}/tasks")]
    assert len(fake.tasks_in(ids.work)) == 2


async def test_a_completed_task_keeps_its_list_as_an_open_one_does(fake, ids, server):
    archive = fake.add_list("Archive")
    fake.add_task(archive, "Filed the tax return", status="completed")
    text = await failed(server, "delete_list", list=archive)
    assert text.endswith(f'The list "Archive" was not deleted: {HELD.format("1 task")}. {FORCE}')
    assert fake.list_named("Archive")


async def test_a_long_list_is_not_read_to_its_end_only_to_be_kept(fake, ids, server):
    fake.max_top = 2  # as Graph does with a list longer than the page asked for
    backlog = fake.add_list("Backlog")
    for number in range(5):
        fake.add_task(backlog, f"Idea {number}")
    text = await failed(server, "delete_list", list="backlog")
    assert text.endswith(
        f'The list "Backlog" was not deleted: {HELD.format("at least 2 tasks")}. {FORCE}'
    )
    assert sent(fake) == [("GET", f"{LISTS}/{backlog}/tasks")]


async def test_an_empty_first_page_that_names_a_next_one_does_not_make_a_list_empty(
    fake, ids, tmp_path
):
    """Graph may answer with a page that holds nothing and still names a next page."""
    backlog = fake.add_list("Backlog")
    fake.add_task(backlog, "Idea")
    tasks = f"{LISTS}/{backlog}/tasks"

    async def empty_first_page(request: httpx.Request) -> httpx.Response:
        response = await fake.transport.handle_async_request(request)
        if request.method == "GET" and request.url.path.endswith(tasks):
            link = f"https://graph.microsoft.com/v1.0{tasks}?$top=100&$skip=100"
            return httpx.Response(200, json={"value": [], "@odata.nextLink": link})
        return response

    server = serve(fake, tmp_path, transport=httpx.MockTransport(empty_first_page))
    text = await failed(server, "delete_list", list="backlog")
    assert text.endswith(
        'The list "Backlog" was not deleted: it may hold tasks that its first page did not show '
        f"(open or completed), which would be deleted with it. {FORCE}"
    )
    assert sent(fake) == [("GET", tasks)] and fake.list_named("Backlog")
    text = await ok(server, "delete_list", list="backlog", force=True)
    assert text == (
        f'Deleted the list "Backlog" and everything in it (how many tasks is not known){WITH_TASKS}'
    )
    assert fake.list_named("Backlog") is None


async def test_a_shared_list_is_kept_unless_force_is_given(fake, ids, server):
    family = fake.add_list("Family", shared=True)
    text = await failed(server, "delete_list", list="Family")
    assert text.endswith(f'The list "Family" was not deleted: {SHARED}. {FORCE}')
    text = await failed(server, "delete_list", list="groceries")
    assert text.endswith(
        f'The list "🛒 Groceries" was not deleted: {HELD.format("2 tasks")}, and {SHARED}. {FORCE}'
    )
    assert fake.list_named("Family")["id"] == family and fake.list_named("🛒 Groceries")
    assert "DELETE" not in {request.method for request in fake.requests}


async def test_force_deletes_a_list_with_everything_in_it(fake, ids, server):
    listing = await ok(server, "find_tasks", list="work")
    slides = handle_of(listing, "Prepare Q4 slides")
    text = await ok(server, "delete_list", list="work", force=True)
    assert text == f'Deleted the list "Work" and everything in it (2 tasks){WITH_TASKS}'
    assert fake.list_named("Work") is None
    assert "Prepare Q4 slides" not in titles(await ok(server, "find_tasks"))
    gone = text_of(await call(server, "get_tasks", tasks=[slides]))
    assert gone.startswith(f"{slides}: This task no longer exists")


async def test_force_deletes_a_shared_list_and_says_who_else_lost_it(fake, ids, server):
    fake.add_list("Family", shared=True)
    text = await ok(server, "delete_list", list="family", force=True)
    assert text == f'Deleted the list "Family"; it was empty.{WAS_SHARED}'
    text = await ok(server, "delete_list", list=ids.groceries, force=True)
    assert text == (
        f'Deleted the list "🛒 Groceries" and everything in it (2 tasks){WITH_TASKS}{WAS_SHARED}'
    )


async def test_force_says_at_least_how_many_tasks_went_with_a_long_list(fake, ids, server):
    fake.max_top = 2
    backlog = fake.add_list("Backlog")
    for number in range(3):
        fake.add_task(backlog, f"Idea {number}")
    text = await ok(server, "delete_list", list="backlog", force=True)
    assert text == f'Deleted the list "Backlog" and everything in it (at least 2 tasks){WITH_TASKS}'


# --- lists that never go -----------------------------------------------------------------


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize(
    ("name", "why"),
    [
        ("tasks", '"Tasks" is the default list of To Do and cannot be deleted.'),
        (
            "Flagged Emails",
            '"Flagged Emails" is the flagged-emails list of To Do and cannot be deleted.',
        ),
        (
            "team board",
            '"Team board" belongs to someone else and cannot be deleted from here. '
            "To be rid of it, leave the list in the To Do app.",
        ),
    ],
)
async def test_built_in_lists_and_lists_of_others_are_refused_before_any_request_about_them(
    fake, server, name, why, force
):
    assert (await failed(server, "delete_list", list=name, force=force)).endswith(why)
    assert sent(fake) == []
    assert len((await ok(server, "list_lists")).splitlines()) == 6


async def test_delete_list_names_the_lists_when_it_finds_none(fake, server):
    text = await failed(server, "delete_list", list="Nowhere", force=True)
    assert text.endswith(
        'No list matches "Nowhere". Lists: Tasks, Work, 🛒 Groceries, Flagged Emails, Team board.'
    )
    assert sent(fake) == []


# --- failures while running --------------------------------------------------------------


@pytest.mark.parametrize("force", [False, True])
async def test_a_list_that_went_before_it_was_looked_into_is_said_to_be_gone(
    fake, ids, tmp_path, force
):
    # Request 1 enumerates the lists, 2 looks into the list and finds none.
    server = serve(fake, tmp_path, transport=breaking(fake, 2, status=404))
    text = await ok(server, "delete_list", list="Work", force=force)
    assert text == 'The list "Work" was already gone: nothing was deleted.'
    assert "DELETE" not in {request.method for request in fake.requests}


async def test_a_list_that_was_looked_into_and_is_not_there_to_delete_was_deleted(
    fake, ids, tmp_path
):
    """Graph carried the DELETE out but answered 504: the second try finds nothing to delete."""
    server = serve(fake, tmp_path, transport=timing_out(fake))
    text = await ok(server, "delete_list", list="Work", force=True)
    assert text == f'Deleted the list "Work" and everything in it (2 tasks){WITH_TASKS}'
    work = f"{LISTS}/{ids.work}"
    assert sent(fake) == [("GET", f"{work}/tasks"), ("DELETE", work), ("DELETE", work)]
    assert fake.list_named("Work") is None


async def test_what_graph_refuses_is_said_as_graph_says_it(fake, ids, tmp_path):
    server = serve(fake, tmp_path, transport=breaking(fake, 3, status=403))  # the DELETE
    text = await failed(server, "delete_list", list="Work", force=True)
    assert text.endswith("Graph API error 403 (Forbidden): Injected failure.")
    assert fake.list_named("Work")


async def test_a_delete_that_does_not_get_through_may_have_happened_all_the_same(
    fake, ids, tmp_path
):
    server = serve(fake, tmp_path, transport=breaking(fake, 3))  # the DELETE never arrives
    text = await failed(server, "delete_list", list="Work", force=True)
    assert text.endswith(
        f'{UNREACHABLE} The list "Work" may or may not have been deleted: '
        "check with list_lists before trying again."
    )


async def test_a_delete_that_graph_answers_with_504_to_the_end_may_have_happened(
    fake, ids, tmp_path
):
    """After the last attempt nothing says whether Graph carried it out; here it did."""
    server = serve(fake, tmp_path, transport=timing_out(fake, times=4))
    text = await failed(server, "delete_list", list="Work", force=True)
    assert text == (
        "Error executing tool delete_list: No valid answer from Microsoft Graph (ReadTimeout: "
        "Graph answered DELETE with 504 Gateway Timeout: the request may or may not have been "
        'carried out). The list "Work" may or may not have been deleted: check with list_lists '
        "before trying again."
    )
    work = f"{LISTS}/{ids.work}"
    assert sent(fake) == [("GET", f"{work}/tasks"), *[("DELETE", work)] * 4]
    assert fake.list_named("Work") is None


async def test_a_list_that_could_not_be_looked_into_is_not_deleted(fake, ids, tmp_path):
    server = serve(fake, tmp_path, transport=breaking(fake, 2, 3))  # the GET and its second try
    text = await failed(server, "delete_list", list="Work", force=True)
    assert text.endswith(f"{UNREACHABLE} Check the network connection and try again.")
    assert sent(fake) == [] and fake.list_named("Work")
