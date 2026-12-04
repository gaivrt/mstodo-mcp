"""create_list and rename_list through the real server, and the names they refuse."""

import pytest
from fake_graph import FakeGraph
from server_harness import NOW, breaking, failed, ok, seed, serve, task_lines

pytestmark = pytest.mark.anyio

DELTA = "/me/todo/lists/delta"
LISTS = "/me/todo/lists"
BLANK = "The name of a list cannot be blank."
TAKEN = 'A list called "{}" already exists; choose another name.'
UNREACHABLE = "No valid answer from Microsoft Graph (ConnectError: All connection attempts failed)."
TIMED_OUT = (
    "No valid answer from Microsoft Graph (ReadTimeout: Graph answered {} with 504 Gateway "
    "Timeout: the request may or may not have been carried out)."
)
LOOK = "check with list_lists before trying again."


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph(now=NOW)


@pytest.fixture
async def ids(fake):
    return await seed(fake)


@pytest.fixture
def server(fake, ids, tmp_path):
    return serve(fake, tmp_path)


def sent(fake: FakeGraph) -> list[tuple[str, str, dict | None]]:
    return [(request.method, request.path, request.json) for request in fake.requests]


# --- create_list -------------------------------------------------------------------------


async def test_create_list_makes_a_list_that_tasks_can_be_put_in_at_once(fake, server):
    assert await ok(server, "create_list", name="  Errands ") == 'Created list "Errands".'
    assert sent(fake) == [("GET", DELTA, None), ("POST", LISTS, {"displayName": "Errands"})]
    assert (await ok(server, "list_lists")).splitlines()[-1] == "Errands"
    text = await ok(server, "create_tasks", list="errands", tasks=[{"title": "Post the parcel"}])
    assert text.endswith("  Post the parcel  [Errands]")


@pytest.mark.parametrize(
    ("name", "existing"),
    [("Work", "Work"), ("work", "Work"), (" WORK ", "Work"), ("flagged emails", "Flagged Emails")],
)
async def test_create_list_refuses_a_name_that_a_list_has_in_any_case(fake, server, name, existing):
    text = await failed(server, "create_list", name=name)
    assert text.endswith(TAKEN.format(existing))
    assert sent(fake) == [("GET", DELTA, None)]  # the list was looked for, nothing was created


@pytest.mark.parametrize("name", ["Groceries", "groceries!", "📦 Groceries"])
async def test_create_list_refuses_a_name_that_a_list_answers_to_without_its_emoji(
    fake, server, name
):
    """Else "groceries" would no longer pick one list."""
    text = await failed(server, "create_list", name=name)
    assert text.endswith(TAKEN.format("🛒 Groceries"))
    assert sent(fake) == [("GET", DELTA, None)]
    assert 'list "🛒 Groceries"' in await ok(server, "find_tasks", list="groceries")


@pytest.mark.parametrize("name", ["", "   "])
async def test_a_list_cannot_be_given_a_blank_name(fake, server, name):
    assert (await failed(server, "create_list", name=name)).endswith(BLANK)
    assert (await failed(server, "rename_list", list="Work", new_name=name)).endswith(BLANK)
    assert {request.method for request in fake.requests} == {"GET"}
    assert fake.list_named("Work")


# --- rename_list -------------------------------------------------------------------------


async def test_rename_list_takes_the_list_by_name_or_by_id(fake, ids, server):
    text = await ok(server, "rename_list", list="work", new_name=" Office ")
    assert text == 'Renamed list "Work" to "Office".'
    text = await ok(server, "rename_list", list=ids.groceries, new_name="Food")
    assert text == 'Renamed list "🛒 Groceries" to "Food".'
    assert sent(fake) == [
        ("GET", DELTA, None),
        ("PATCH", f"{LISTS}/{ids.work}", {"displayName": "Office"}),
        ("GET", DELTA, None),
        ("PATCH", f"{LISTS}/{ids.groceries}", {"displayName": "Food"}),
    ]
    assert fake.list_named("Office")["id"] == ids.work
    assert fake.list_named("Food")["id"] == ids.groceries


async def test_the_tasks_of_a_renamed_list_keep_their_handles(server):
    before = task_lines(await ok(server, "find_tasks", list="work"))
    await ok(server, "rename_list", list="work", new_name="Office")
    assert len(before) == 2
    assert task_lines(await ok(server, "find_tasks", list="office")) == before


async def test_rename_list_refuses_the_name_of_another_list(fake, ids, server):
    text = await failed(server, "rename_list", list="Work", new_name="tasks")
    assert text.endswith(TAKEN.format("Tasks"))
    assert sent(fake) == [("GET", DELTA, None)]
    assert fake.list_named("Work")["id"] == ids.work


async def test_rename_list_refuses_a_name_that_another_list_answers_to(fake, ids, server):
    text = await failed(server, "rename_list", list="Work", new_name="Groceries")
    assert text.endswith(TAKEN.format("🛒 Groceries"))
    assert sent(fake) == [("GET", DELTA, None)]
    assert fake.list_named("Work")["id"] == ids.work


async def test_rename_list_may_change_only_the_case_of_a_name(fake, ids, server):
    text = await ok(server, "rename_list", list="work", new_name="WORK")
    assert text == 'Renamed list "Work" to "WORK".'
    assert fake.list_named("WORK")["id"] == ids.work


async def test_rename_list_may_change_what_is_around_the_name_of_the_list_itself(fake, ids, server):
    text = await ok(server, "rename_list", list="groceries", new_name="🛒 Groceries")
    assert text == 'Renamed list "🛒 Groceries" to "🛒 Groceries".'
    text = await ok(server, "rename_list", list="groceries", new_name="Groceries")
    assert text == 'Renamed list "🛒 Groceries" to "Groceries".'
    assert fake.list_named("Groceries")["id"] == ids.groceries


async def test_rename_list_names_the_lists_when_it_finds_none(fake, server):
    text = await failed(server, "rename_list", list="Nowhere", new_name="Somewhere")
    assert text.endswith(
        'No list matches "Nowhere". Lists: Tasks, Work, 🛒 Groceries, Flagged Emails, Team board.'
    )
    assert sent(fake) == [("GET", DELTA, None)]


# --- failures while running --------------------------------------------------------------


async def test_what_graph_refuses_is_said_as_graph_says_it(fake, ids, tmp_path):
    server = serve(fake, tmp_path, transport=breaking(fake, 2, status=403))  # the POST
    text = await failed(server, "create_list", name="Errands")
    assert text.endswith("Graph API error 403 (Forbidden): Injected failure.")
    assert fake.list_named("Errands") is None


@pytest.mark.parametrize("status", [None, 504])  # the connection breaks, or the gateway gives up
async def test_a_creation_that_got_no_answer_may_or_may_not_have_happened(
    fake, ids, tmp_path, status
):
    server = serve(fake, tmp_path, transport=breaking(fake, 2, status=status))  # the POST
    text = await failed(server, "create_list", name=" Errands ")
    why = TIMED_OUT.format("POST") if status else UNREACHABLE
    assert text == (
        f'Error executing tool create_list: {why} The list "Errands" may or may not have been '
        f"created: {LOOK}"
    )
    assert [request.method for request in fake.requests] == ["GET", "POST"][: 2 if status else 1]


@pytest.mark.parametrize("status", [None, 504])
async def test_a_renaming_that_got_no_answer_may_or_may_not_have_happened(
    fake, ids, tmp_path, status
):
    server = serve(fake, tmp_path, transport=breaking(fake, 2, status=status))  # the PATCH
    text = await failed(server, "rename_list", list="work", new_name=" Office ")
    why = TIMED_OUT.format("PATCH") if status else UNREACHABLE
    assert text == (
        f'Error executing tool rename_list: {why} The list "Work" may or may not have been '
        f'renamed to "Office": {LOOK}'
    )
    assert fake.list_named("Work")["id"] == ids.work


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [("create_list", {"name": "Errands"}), ("rename_list", {"list": "Work", "new_name": "Office"})],
)
async def test_a_list_write_that_could_not_read_the_lists_sent_nothing(
    fake, ids, tmp_path, tool, arguments
):
    server = serve(fake, tmp_path, transport=breaking(fake, 1, 2))  # the read and its second try
    text = await failed(server, tool, **arguments)
    assert text.endswith(f"{UNREACHABLE} Check the network connection and try again.")
    assert sent(fake) == []
