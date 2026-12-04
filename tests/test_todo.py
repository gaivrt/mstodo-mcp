"""The To Do service against the fake Graph: lists, tasks, details and what they cost."""

from datetime import date, datetime

import anyio
import httpx
import pytest
from fake_graph import FakeGraph
from fake_helpers import kept
from server_harness import EXPENSE_NOTE, NOW, SHANGHAI, graph_request, seed, wall

from mstodo_mcp.graph import Graph, GraphError
from mstodo_mcp.ids import IdStore, UnknownTask
from mstodo_mcp.model import Attachment, Link, Task, TaskList, numbered_steps
from mstodo_mcp.todo import LISTS, PAGE_SIZE, Todo, gone, match_list

pytestmark = pytest.mark.anyio

GONE = (
    "This task no longer exists (deleted or moved in another app?). "
    "Run find_tasks to look it up again."
)


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph(now=NOW)


@pytest.fixture
async def todo_behind(fake, tmp_path):
    """Build services on the fake's data, each behind the transport it is given."""
    store, graphs = IdStore(tmp_path / "ids.sqlite3"), []

    def build(transport: httpx.AsyncBaseTransport) -> Todo:
        graphs.append(Graph(fake.get_token, transport=transport))
        return Todo(graphs[-1], store, SHANGHAI)

    yield build
    for graph in graphs:
        await graph.aclose()
    store.close()


@pytest.fixture
def todo(fake, todo_behind) -> Todo:
    return todo_behind(fake.transport)


def a_list(name: str, list_id: str) -> TaskList:
    return TaskList(id=list_id, name=name, wellknown="none", is_shared=False, is_owner=True)


def task_path(list_id: str, task_id: str) -> str:
    return f"{LISTS}/{list_id}/tasks/{task_id}"


# --- lists -------------------------------------------------------------------------------


async def test_lists_come_from_the_delta_endpoint_with_their_flags(fake, todo):
    ids = await seed(fake)
    fake.partial_lists = 2  # the plain endpoint would leave three lists out
    lists = await todo.lists()
    names = ["Tasks", "Work", "🛒 Groceries", "Flagged Emails", "Team board"]
    assert [item.name for item in lists] == names
    assert lists[0] == TaskList(ids.default, "Tasks", "defaultList", is_shared=False, is_owner=True)
    assert lists[3].wellknown == "flaggedEmails"
    assert lists[4] == TaskList(ids.team, "Team board", "none", is_shared=True, is_owner=False)
    assert [record.path for record in fake.requests] == [f"{LISTS}/delta"]


async def test_lists_follow_every_delta_page(fake, todo):
    for number in range(12):
        fake.add_list(f"List {number}")
    assert [item.name for item in await todo.lists()] == [f"List {n}" for n in range(12)]
    assert [record.params.get("$skiptoken") for record in fake.requests] == [None, "5", "10"]


async def test_lists_skip_what_delta_reports_as_removed(todo_behind):
    kept = {"id": "a", "displayName": "Tasks", "wellknownListName": "defaultList"}
    page = {"value": [kept | {"isOwner": True, "isShared": False}, {"id": "b", "@removed": {}}]}
    todo = todo_behind(httpx.MockTransport(lambda request: httpx.Response(200, json=page)))
    assert await todo.lists() == [TaskList("a", "Tasks", "defaultList", False, True)]


# --- naming a list -----------------------------------------------------------------------

KNOWN = [
    a_list("Tasks", "id-tasks"),
    a_list("Work", "id-work"),
    a_list("🛒 Groceries", "id-groceries"),
    a_list("Team board", "id-team"),
]


@pytest.mark.parametrize(
    ("ref", "list_id"),
    [
        ("Work", "id-work"),
        ("work", "id-work"),
        ("TEAM BOARD", "id-team"),
        ("id-work", "id-work"),
        ("🛒 Groceries", "id-groceries"),
        ("groceries", "id-groceries"),  # without the emoji
        ("Groceries!", "id-groceries"),
        (" team board ", "id-team"),
    ],
)
def test_a_list_is_named_by_id_by_name_or_by_name_without_decoration(ref, list_id):
    assert match_list(KNOWN, ref).id == list_id


def test_an_exact_name_wins_over_a_decorated_one():
    lists = [a_list("🛒 Groceries", "decorated"), a_list("Groceries", "plain")]
    assert match_list(lists, "groceries").id == "plain"
    assert match_list(lists, "🛒 groceries").id == "decorated"


def test_an_unknown_list_is_an_error_that_names_the_lists():
    with pytest.raises(ValueError) as error:
        match_list(KNOWN, "Nope")
    assert (
        str(error.value) == 'No list matches "Nope". Lists: Tasks, Work, 🛒 Groceries, Team board.'
    )


def test_lists_that_share_a_name_are_told_apart_by_id():
    lists = [a_list("Work", "id-1"), a_list("work", "id-2"), a_list("Home", "id-3")]
    with pytest.raises(ValueError) as error:
        match_list(lists, "WORK")
    message = str(error.value)
    assert '"WORK" matches more than one list: Work (id: id-1), work (id: id-2).' in message
    assert "Home" not in message
    assert match_list(lists, "id-2").name == "work"
    with pytest.raises(ValueError, match=r"Lists: Work \(id: id-1\), work \(id: id-2\), Home\."):
        match_list(lists, "Nope")


def test_decorated_names_can_be_ambiguous_too():
    lists = [a_list("🛒 Groceries", "id-1"), a_list("Groceries ✅", "id-2"), a_list("Work", "id-3")]
    with pytest.raises(ValueError, match="more than one list: 🛒 Groceries, Groceries ✅. "):
        match_list(lists, "groceries")


@pytest.mark.parametrize("ref", ["", "  ", "!!", "⭐"])
def test_a_name_without_letters_or_digits_matches_only_exactly(ref):
    lists = [a_list("🎯", "id-1"), a_list("Work", "id-2")]
    assert match_list(lists, "🎯").id == "id-1"
    with pytest.raises(ValueError, match="No list matches"):
        match_list(lists, ref)


async def test_resolve_list_looks_the_name_up_in_the_account(fake, todo):
    ids = await seed(fake)
    assert (await todo.resolve_list("groceries")).id == ids.groceries
    with pytest.raises(ValueError, match="Lists: Tasks, Work, 🛒 Groceries, Flagged Emails, Team"):
        await todo.resolve_list("Nope")


# --- tasks -------------------------------------------------------------------------------


async def test_open_tasks_of_every_list_are_decoded_into_the_users_zone(fake, todo):
    ids = await seed(fake)
    extra = fake.add_task(ids.default, "Muted", reminderDateTime=wall("2026-12-05T08:00:00"))
    fake.task(extra)["isReminderOn"] = False  # as another app may have left it
    tasks = {task.title: task for task in await todo.tasks(await todo.lists())}
    assert len(tasks) == 9 and "Book flights" not in tasks
    assert tasks["Submit expense report"] == Task(
        id=ids.expense,
        list_id=ids.work,
        list_name="Work",
        title="Submit expense report",
        status="notStarted",
        importance="high",
        due=date(2026, 12, 2),
        completed=None,
        reminder=datetime(2026, 12, 2, 9, 0, tzinfo=SHANGHAI),
        # The whole recurrence as a GET shows it: the pattern filled up, the range with it.
        recurrence=kept("weekly", "2026-12-02", daysOfWeek=["monday", "wednesday"]),
        note=EXPENSE_NOTE,
        categories=("Finance", "Urgent"),
        has_attachments=True,
        created=datetime(2026, 11, 20, 14, 3, tzinfo=SHANGHAI),
        modified=datetime(2026, 12, 1, 9, 12, tzinfo=SHANGHAI),
    )
    assert tasks["Submit expense report"].created.isoformat() == "2026-11-20T14:03:00+08:00"
    assert tasks["Call dentist"].reminder.isoformat() == "2026-12-04T15:00:00+08:00"
    assert tasks["Re: contract renewal"].note == "Please sign & return by Friday."  # from html
    assert tasks["Prepare Q4 slides"].status == "inProgress"
    plain = tasks["Renew passport"]
    assert (plain.due, plain.reminder, plain.recurrence, plain.note) == (None, None, None, "")
    assert (plain.importance, plain.categories, plain.has_attachments) == ("low", (), False)
    assert tasks["Muted"].id == extra and tasks["Muted"].reminder is None  # the reminder is off


async def test_completed_tasks_are_fetched_on_their_own(fake, todo):
    ids = await seed(fake)
    [done] = await todo.tasks(await todo.lists(), completed_since=date(2026, 12, 3))
    assert (done.id, done.title, done.status) == (ids.flights, "Book flights", "completed")
    assert done.completed == date(2026, 12, 3)


async def test_completed_tasks_are_asked_for_from_the_day_before(fake, todo):
    """A stamp is a UTC value, which can be of the day before the day the task was completed on.

    So the tasks stamped on the day before come as well; the caller cuts on Task.completed.
    """
    await seed(fake)  # Book flights: stamped 2026-12-03T00:00:00
    lists = await todo.lists()
    assert [task.title for task in await todo.tasks(lists, completed_since=date(2026, 12, 4))] == [
        "Book flights"
    ]
    assert await todo.tasks(lists, completed_since=date(2026, 12, 5)) == []


async def test_tasks_cost_one_filtered_request_per_list(fake, todo):
    await seed(fake)
    lists = await todo.lists()
    since = "status eq 'completed' and completedDateTime/dateTime ge '2026-11-26T00:00:00'"
    for day, condition in ((None, "status ne 'completed'"), (date(2026, 11, 27), since)):
        fake.requests.clear()
        await todo.tasks(lists[:3], completed_since=day)
        assert sorted(record.path for record in fake.requests) == sorted(
            f"{LISTS}/{item.id}/tasks" for item in lists[:3]
        )
        expected = {"$filter": condition, "$top": str(PAGE_SIZE)}
        assert all(record.params == expected for record in fake.requests)
    assert fake.peak_in_flight <= 4


async def test_a_list_longer_than_one_page_is_read_to_its_end_in_graph_order(fake, todo):
    big = fake.add_list("Big")
    for number in range(2 * PAGE_SIZE + 5):
        fake.add_task(big, f"Task {number}")
    tasks = await todo.tasks(await todo.lists())
    assert [task.title for task in tasks] == [f"Task {n}" for n in range(2 * PAGE_SIZE + 5)]


async def test_lists_are_fetched_at_the_same_time(fake, todo_behind):
    await seed(fake)
    waiting, together = 0, anyio.Event()

    async def hold_until_four_wait(request: httpx.Request) -> httpx.Response:
        nonlocal waiting
        if request.url.path.endswith("/tasks"):
            waiting += 1
            if waiting == 4:  # as many as the Graph client sends at once
                together.set()
            await together.wait()
        return await fake.transport.handle_async_request(request)

    todo = todo_behind(httpx.MockTransport(hold_until_four_wait))
    lists = await todo.lists()
    with anyio.fail_after(5):  # fetching one list after the other would wait forever
        tasks = await todo.tasks(lists)
    assert len(tasks) == 8 and waiting == 5


async def test_a_graph_error_in_one_list_is_raised_as_itself(fake, todo):
    await seed(fake)
    lists = await todo.lists()
    fake.fail_next(403)
    with pytest.raises(GraphError) as error:  # not wrapped in an ExceptionGroup
        await todo.tasks(lists)
    assert error.value.status == 403


async def test_handles_are_registered_for_exactly_the_tasks_given(fake, todo):
    await seed(fake)
    tasks = await todo.tasks(await todo.lists())
    handles = todo.handles(tasks[:3])
    assert len(set(handles)) == 3
    assert [todo.ids.resolve(handle) for handle in handles] == [
        (task.list_id, task.id) for task in tasks[:3]
    ]
    assert todo.handles(tasks[:3]) == handles
    with pytest.raises(UnknownTask):
        todo.ids.resolve(tasks[3].id)


# --- details -----------------------------------------------------------------------------


async def test_details_carry_the_task_with_its_steps_links_and_attachments(fake, todo):
    ids = await seed(fake)
    handles = [todo.ids.handle_for(ids.work, ids.expense)]
    handles += [todo.ids.handle_for(ids.default, ids.dentist)]
    expense, dentist = await todo.details(handles)
    assert [expense.handle, dentist.handle] == handles
    assert (expense.task.id, expense.task.list_name) == (ids.expense, "Work")
    assert expense.task.note == EXPENSE_NOTE
    assert [(step.name, step.checked) for step in expense.steps] == [
        ("Collect receipts", True),
        ("Fill in the form", False),
    ]
    assert expense.links == (Link("Expense portal", "https://example.com/expenses"),)
    assert expense.attachments == (Attachment("receipt.pdf", "application/pdf", 122_880),)
    assert (dentist.steps, dentist.links, dentist.attachments) == ((), (), ())
    # Attachments are only asked for when the task says it has some.
    one, other = task_path(ids.work, ids.expense), task_path(ids.default, ids.dentist)
    children = [f"{one}/checklistItems", f"{one}/linkedResources", f"{one}/attachments"]
    children += [f"{other}/checklistItems", f"{other}/linkedResources"]
    assert sorted(record.path for record in fake.requests) == sorted(
        [f"{LISTS}/delta", one, other, *children]
    )
    assert all(record.params == {} for record in fake.requests)


def test_steps_are_numbered_in_the_order_graph_returns_them():
    """Real Graph returned steps in the order they were made, and their stamps do not tell it.

    Some time after a step was made Graph drops the fraction of its second: s2 and s3 below read
    09.0706443 and 09.5162053 at first and the same whole second later. The ids are in no order.
    """

    def raw(step_id: str, name: str, created: str) -> dict:
        return {
            "id": step_id,
            "displayName": name,
            "createdDateTime": f"2026-12-03T19:32:{created}Z",
        }

    made = [raw("3a8c", "s1", "08"), raw("bcd0", "s2", "09"), raw("920e", "s3", "09")]
    assert [step.name for step in numbered_steps(made)] == ["s1", "s2", "s3"]
    assert [step.name for step in numbered_steps(made[::-1])] == ["s3", "s2", "s1"]  # no sort
    # A stamp that still has its fraction beside one that lost it: nothing is made of either.
    mixed = [raw("zzz", "a", "09"), raw("mmm", "b", "09.5162053"), raw("aaa", "c", "08.5931467")]
    assert [step.id for step in numbered_steps(mixed)] == ["zzz", "mmm", "aaa"]


async def test_details_report_unknown_and_deleted_tasks_in_their_place(fake, todo):
    ids = await seed(fake)
    unknown = "zzzzz: Unknown task 'zzzzz'. Run find_tasks to look it up first."
    assert await todo.details(["zzzzz"]) == [unknown]
    assert fake.requests == []  # nothing to ask Graph for
    known = todo.ids.handle_for(ids.default, ids.dentist)
    deleted = todo.ids.handle_for(ids.default, ids.passport)
    await graph_request(fake, "DELETE", task_path(ids.default, ids.passport))
    # A handle in any case and the Graph id of a registered task both name that task.
    results = await todo.details(["zzzzz", known.upper(), deleted, ids.dentist])
    assert results[0] == unknown
    assert (results[1].handle, results[1].task.title) == (known, "Call dentist")
    assert results[2] == f"{deleted}: {GONE}"
    assert results[3] == results[1]
    with pytest.raises(UnknownTask):  # the handle of the deleted task is forgotten
        todo.ids.resolve(deleted)
    assert todo.ids.resolve(known) == (ids.default, ids.dentist)


async def test_a_task_whose_list_was_deleted_is_gone(fake, todo):
    ids = await seed(fake)
    handle = todo.ids.handle_for(ids.team, ids.roadmap)
    await graph_request(fake, "DELETE", f"{LISTS}/{ids.team}")
    assert await todo.details([handle]) == [f"{handle}: {GONE}"]
    with pytest.raises(UnknownTask):
        todo.ids.resolve(handle)


async def test_another_graph_error_is_the_line_of_its_task_and_keeps_the_handle(fake, todo_behind):
    ids = await seed(fake)

    async def forbid_steps(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(f"{ids.dentist}/checklistItems"):
            error = {"code": "ErrorAccessDenied", "message": "Access is denied."}
            return httpx.Response(403, json={"error": error})
        return await fake.transport.handle_async_request(request)

    todo = todo_behind(httpx.MockTransport(forbid_steps))
    handle = todo.ids.handle_for(ids.default, ids.dentist)
    other = todo.ids.handle_for(ids.default, ids.passport)
    refused, shown = await todo.details([handle, other])
    assert refused == f"{handle}: Graph API error 403 (ErrorAccessDenied): Access is denied."
    assert (shown.handle, shown.task.title) == (other, "Renew passport")
    assert todo.ids.resolve(handle) == (ids.default, ids.dentist)  # the task may well be there


async def test_a_broken_connection_for_one_task_ends_the_call(fake, todo_behind):
    ids = await seed(fake)

    async def cut_off(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(ids.dentist):
            raise httpx.ConnectError("All connection attempts failed", request=request)
        return await fake.transport.handle_async_request(request)

    todo = todo_behind(httpx.MockTransport(cut_off))
    handles = [todo.ids.handle_for(ids.default, task) for task in (ids.passport, ids.dentist)]
    with pytest.raises(httpx.ConnectError):  # as itself, although it happened in a task group
        await todo.details(handles)
    assert todo.ids.resolve(handles[1]) == (ids.default, ids.dentist)


@pytest.mark.parametrize(
    ("status", "message", "reading", "is_gone"),
    [
        (404, "The specified object was not found in the store.", True, True),
        (404, "The specified object was not found in the store.", False, True),
        # What real Graph says of a task that is addressed through a list it is not in.
        (400, "Parent folder specified does not contain a Task with given Id", True, True),
        (400, "Parent folder specified does not contain a Task with given Id", False, True),
        # Its words for an id that is not one, and for a body it does not take: when only an
        # address was sent, they are about the address.
        (400, "Invalid request", True, True),
        (400, "Invalid request", False, False),
        (403, "Access is denied.", True, False),
        (500, "Parent folder specified does not contain a Task with given Id", True, False),
    ],
)
def test_what_graph_says_of_a_task_that_is_gone(status, message, reading, is_gone):
    assert gone(GraphError(status, "invalidRequest", message), reading=reading) is is_gone
