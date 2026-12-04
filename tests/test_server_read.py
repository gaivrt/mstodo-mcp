"""list_lists and find_tasks through the real server, on the in-memory MCP client."""

import re

import pytest
from fake_graph import FakeGraph
from server_harness import NOW, failed, handle_of, ok, seed, serve, task_lines, titles, wall

pytestmark = pytest.mark.anyio

DELTA = "/me/todo/lists/delta"
TODAY_IN_SHANGHAI = "Today is Fri 2026-12-04 (Asia/Shanghai)."
OPEN_IN_ORDER = [
    "Submit expense report",  # due Wed 12-02
    "Call dentist",  # due Fri 12-04, created first
    "Order veg box",  # due Fri 12-04
    "Buy oat milk",  # due Sat 12-05
    "Prepare Q4 slides",  # due Fri 12-11
    "Review roadmap with Dana",  # due Sat 12-12
    "Re: contract renewal",  # no due date, normal importance
    "Renew passport",  # no due date, low importance
]


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph(now=NOW)


@pytest.fixture
async def ids(fake):
    return await seed(fake)


@pytest.fixture
def server(fake, ids, tmp_path):
    return serve(fake, tmp_path)


def tasks_path(list_id: str) -> str:
    return f"/me/todo/lists/{list_id}/tasks"


# --- one call covers every list ----------------------------------------------------------


async def test_due_today_across_three_lists_takes_one_call(fake, ids, server):
    text = await ok(server, "find_tasks", view="today")
    lines = text.splitlines()
    assert lines[:3] == [TODAY_IN_SHANGHAI, '3 tasks, view "today".', ""]
    assert [line.split("  ", 1)[1] for line in lines[3:]] == [
        "Submit expense report  (due Wed 2026-12-02, overdue 2d; high; repeats; "
        "reminder 2026-12-02 09:00; note; attachments; #Finance; #Urgent)  [Work]",
        "Call dentist  (due Fri 2026-12-04, today; reminder 2026-12-04 15:00)  [Tasks]",
        "Order veg box  (due Fri 2026-12-04, today; repeats)  [🛒 Groceries]",
    ]
    handles = [line.split("  ")[0] for line in lines[3:]]
    assert len(set(handles)) == 3 and all(re.fullmatch(r"[a-z0-9]{5,}", h) for h in handles)
    # One delta request and one tasks request per list: nothing is asked per task.
    every_list = (ids.default, ids.work, ids.groceries, ids.flagged, ids.team)
    assert sorted(record.path for record in fake.requests) == sorted(
        [DELTA, *map(tasks_path, every_list)]
    )


async def test_every_view_selects_and_sorts(server):
    assert titles(await ok(server, "find_tasks")) == OPEN_IN_ORDER
    assert titles(await ok(server, "find_tasks", view="overdue")) == ["Submit expense report"]
    upcoming = await ok(server, "find_tasks", view="upcoming")
    assert upcoming.splitlines()[1] == '2 tasks, view "upcoming", days 7.'
    assert titles(upcoming) == ["Buy oat milk", "Prepare Q4 slides"]
    assert "(due Sat 2026-12-05, tomorrow)" in task_lines(upcoming)[0]
    assert titles(await ok(server, "find_tasks", view="upcoming", days=8)) == OPEN_IN_ORDER[3:6]
    assert titles(await ok(server, "find_tasks", view="important")) == ["Submit expense report"]
    completed = await ok(server, "find_tasks", view="completed")
    assert completed.splitlines()[1] == '1 task, view "completed", days 7.'
    assert task_lines(completed)[0].endswith("Book flights  (completed 2026-12-03)  [Tasks]")
    nothing = await ok(server, "find_tasks", view="completed", list="Work")
    assert nothing.splitlines() == [
        TODAY_IN_SHANGHAI,
        'No tasks, view "completed", days 7, list "Work".',
    ]


async def test_a_completion_date_is_the_users_day_however_graph_stamped_it(fake, ids, server):
    """Not always midnight UTC: the completed copy of a repeating task has local midnight."""
    done = {"status": "completed"}
    fake.add_task(ids.work, "Copy", **done, completedDateTime=wall("2026-12-04"))  # 12-03 16:00 UTC
    fake.add_task(ids.work, "Posted", **done, completedDateTime=wall("2026-12-03"))  # 12-02 16:00
    fake.add_task(ids.work, "Plain", **done)  # midnight UTC of the fake's day
    lines = task_lines(await ok(server, "find_tasks", view="completed", list="work"))
    assert {tuple(line.split("  ")[1:]) for line in lines} == {
        ("Copy", "(completed 2026-12-04)"),
        ("Posted", "(completed 2026-12-03)"),
        ("Plain", "(completed 2026-12-04)"),
    }


async def test_list_lists_shows_every_list_with_its_flags(server):
    assert await ok(server, "list_lists") == (
        "5 lists:\n"
        "Tasks  (default)\n"
        "Work\n"
        "🛒 Groceries  (shared)\n"
        "Flagged Emails  (flagged emails)\n"
        "Team board  (shared, not owner)"
    )


# --- what is asked of Graph --------------------------------------------------------------


async def test_lists_are_enumerated_through_delta_even_when_the_plain_endpoint_is_partial(
    fake, ids, server
):
    fake.partial_lists = 2
    for number in range(3):  # eight lists: more than one delta page
        fake.add_task(fake.add_list(f"Extra {number}"), f"Extra task {number}")
    assert (await ok(server, "list_lists")).splitlines()[0] == "8 lists:"
    assert len(task_lines(await ok(server, "find_tasks"))) == 11
    paths = [record.path for record in fake.requests]
    assert "/me/todo/lists" not in paths
    assert paths.count(DELTA) == 4  # two pages for each of the two calls


async def test_a_list_longer_than_one_page_is_read_completely(fake, ids, server):
    big = fake.add_list("Big")
    for number in range(230):
        fake.add_task(big, f"Bulk {number:03}")
    text = await ok(server, "find_tasks", list="Big", limit=200)
    assert text.splitlines()[1] == '230 tasks, view "open", list "Big". Showing 1-200.'
    assert len(task_lines(text)) == 200
    pages = [record.params for record in fake.requests if record.path == tasks_path(big)]
    assert [page.get("$skip", "0") for page in pages] == ["0", "100", "200"]
    assert {page["$top"] for page in pages} == {"100"}


async def test_no_request_carries_a_query_option_that_graph_gets_wrong(fake, ids, server):
    listing = await ok(server, "find_tasks", list="Work", query="report", category="Finance")
    await ok(server, "find_tasks", view="completed")
    await ok(server, "list_lists")
    await ok(server, "get_tasks", tasks=[handle_of(listing, "Submit expense report")])
    assert len(fake.requests) > 10
    for record in fake.requests:
        assert record.method == "GET"
        assert set(record.params) <= {"$filter", "$top"}, record  # the seed needs no next page
    filters = {record.params["$filter"] for record in fake.requests if record.params}
    since = "completedDateTime/dateTime ge '2026-11-26T00:00:00'"  # a week back, and a day
    assert filters == {"status ne 'completed'", f"status eq 'completed' and {since}"}


# --- search, category and list filters ---------------------------------------------------


async def test_search_words_must_all_occur_in_title_note_or_categories(server):
    dana = await ok(server, "find_tasks", query="dana")  # in a note and in a title
    assert titles(dana) == ["Submit expense report", "Review roadmap with Dana"]
    report = await ok(server, "find_tasks", query="REPORT  finance")  # a title and a category
    assert report.splitlines()[1] == '1 task, view "open", query "REPORT finance".'
    assert titles(report) == ["Submit expense report"]
    assert titles(await ok(server, "find_tasks", query="renewal sign")) == ["Re: contract renewal"]
    nothing = await ok(server, "find_tasks", query="report dentist")
    assert nothing.splitlines()[1] == 'No tasks, view "open", query "report dentist".'


async def test_category_filter_matches_the_whole_category_in_any_case(server):
    text = await ok(server, "find_tasks", category="finance")
    assert text.splitlines()[1] == '2 tasks, view "open", category "finance".'
    assert titles(text) == ["Submit expense report", "Prepare Q4 slides"]
    assert titles(await ok(server, "find_tasks", category="fin")) == []


async def test_a_category_is_found_as_a_task_line_shows_it_with_its_hash(fake, ids, server):
    fake.add_task(ids.work, "Fix #123 in the importer")
    both = ["Submit expense report", "Prepare Q4 slides"]
    text = await ok(server, "find_tasks", category="#Finance")
    assert text.splitlines()[1] == '2 tasks, view "open", category "#Finance".'
    assert titles(text) == both
    for query in ("finance", "#finance", "#fin"):
        assert titles(await ok(server, "find_tasks", query=query)) == both
    assert titles(await ok(server, "find_tasks", query="#urgent")) == ["Submit expense report"]
    assert titles(await ok(server, "find_tasks", query="#123")) == ["Fix #123 in the importer"]
    assert titles(await ok(server, "find_tasks", category="#fin")) == []


async def test_list_filter_takes_a_name_in_any_case_without_its_emoji_or_an_id(fake, ids, server):
    text = await ok(server, "find_tasks", list="groceries")
    assert text.splitlines()[1] == '2 tasks, view "open", list "🛒 Groceries".'
    assert [line.split("  ", 1)[1] for line in task_lines(text)] == [  # no [List] at the end
        "Order veg box  (due Fri 2026-12-04, today; repeats)",
        "Buy oat milk  (due Sat 2026-12-05, tomorrow)",
    ]
    assert [record.path for record in fake.requests] == [DELTA, tasks_path(ids.groceries)]
    by_id = await ok(server, "find_tasks", list=ids.work)
    assert by_id.splitlines()[1] == '2 tasks, view "open", list "Work".'
    assert titles(by_id) == ["Submit expense report", "Prepare Q4 slides"]


async def test_an_unknown_or_ambiguous_list_is_an_error_that_names_the_candidates(
    fake, ids, server
):
    unknown = await failed(server, "find_tasks", list="Nope")
    assert unknown.endswith(
        'No list matches "Nope". Lists: Tasks, Work, 🛒 Groceries, Flagged Emails, Team board.'
    )
    twin = fake.add_list("work")
    ambiguous = await failed(server, "find_tasks", list="Work")
    assert f"more than one list: Work (id: {ids.work}), work (id: {twin})." in ambiguous
    lines = (await ok(server, "list_lists")).splitlines()
    assert lines[2] == f"Work  (id: {ids.work})" and lines[-1] == f"work  (id: {twin})"
    assert titles(await ok(server, "find_tasks", list=twin)) == []


# --- paging and argument checks ----------------------------------------------------------


async def test_limit_and_cursor_page_through_the_whole_result(server):
    seen, arguments, summaries = [], {"limit": 3}, []
    for _ in range(3):
        text = await ok(server, "find_tasks", **arguments)
        seen += titles(text)
        summaries.append((text.splitlines()[1], text.splitlines()[-1]))
        more = re.search(r'cursor="([\d-]+)"\.$', text)
        arguments = {"limit": 3, "cursor": more[1] if more else None}
    assert seen == OPEN_IN_ORDER
    again = r'{} more: call find_tasks again with the same arguments and cursor="\d+(-\d+){{3}}"\.'
    assert summaries[0][0] == '8 tasks, view "open". Showing 1-3.'
    assert re.fullmatch(again.format(5), summaries[0][1])
    assert summaries[1][0] == '8 tasks, view "open". Showing 4-6.'
    assert re.fullmatch(again.format(2), summaries[1][1])
    assert summaries[2][0] == '8 tasks, view "open". Showing 7-8.'
    assert summaries[2][1].endswith("Renew passport  (low)  [Tasks]")  # no footer on the last page


async def test_only_the_tasks_shown_get_a_handle(ids, server):
    await ok(server, "find_tasks", limit=2)
    text = await ok(server, "get_tasks", tasks=[ids.expense, ids.passport])
    shown, hidden = text.split("\n\n---\n\n")
    assert shown.splitlines()[0].endswith("  Submit expense report")
    assert hidden.startswith(f"{ids.passport}: Unknown task ")


async def test_blank_optional_arguments_count_as_left_out(server):
    blank = await ok(server, "find_tasks", list="", query="  ", category="", cursor="")
    assert blank == await ok(server, "find_tasks")


@pytest.mark.parametrize("cursor", ["abc", "-3", "1.5", "8", "50", "1-2", "1-2-3-4-5"])
async def test_a_cursor_that_cannot_be_read_is_an_error_that_says_the_way_out(server, cursor):
    """An offset, which a cursor was before it named a place, is such a cursor too."""
    assert await failed(server, "find_tasks", cursor=cursor) == (
        f'Error executing tool find_tasks: Cursor "{cursor}" cannot be read: it is not a cursor '
        "from the last line of a find_tasks answer. Call find_tasks again without cursor to "
        "start from the first task."
    )


@pytest.mark.parametrize(
    ("arguments", "accepted"),
    [
        ({"view": "someday"}, "'open', 'today', 'overdue', 'upcoming', 'important' or 'completed'"),
        ({"days": 0}, "greater than or equal to 1"),
        ({"days": 3651}, "less than or equal to 3650"),
        ({"limit": 0}, "greater than or equal to 1"),
        ({"limit": 201}, "less than or equal to 200"),
        ({"cursor": 3}, "valid string"),
    ],
)
async def test_an_invalid_argument_is_an_error_that_says_what_is_accepted(
    fake, server, arguments, accepted
):
    assert accepted in await failed(server, "find_tasks", **arguments)
    assert fake.requests == []


# --- time zones --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("written_in", "timezone"),
    [("China Standard Time", "Asia/Shanghai"), ("Eastern Standard Time", "America/New_York")],
)
async def test_a_due_date_keeps_its_calendar_day_in_the_zone_it_was_written_in(
    fake, tmp_path, written_in, timezone
):
    tasks = fake.add_list("Tasks", wellknown="defaultList")
    fake.add_task(tasks, "Pay rent", dueDateTime=wall("2026-12-10", written_in))
    text = await ok(serve(fake, tmp_path, timezone=timezone), "find_tasks")
    assert task_lines(text)[0].endswith("Pay rent  (due Thu 2026-12-10)  [Tasks]")


async def test_today_and_wall_times_follow_the_zone_of_the_server(fake, tmp_path):
    # The clock stands at Fri 11:00 in Shanghai, which is still Thu 22:00 in New York.
    tasks = fake.add_list("Tasks", wellknown="defaultList")
    eastern = "Eastern Standard Time"
    fake.add_task(
        tasks,
        "Pay rent",
        dueDateTime=wall("2026-12-04", eastern),
        reminderDateTime=wall("2026-12-04T09:30:00", eastern),
        isReminderOn=True,
    )
    new_york = serve(fake, tmp_path / "new-york", timezone="America/New_York")
    assert (await ok(new_york, "find_tasks", view="today")).splitlines() == [
        "Today is Thu 2026-12-03 (America/New_York).",
        'No tasks, view "today".',
    ]
    upcoming = task_lines(await ok(new_york, "find_tasks", view="upcoming"))
    assert upcoming[0].endswith(
        "Pay rent  (due Fri 2026-12-04, tomorrow; reminder 2026-12-04 09:30)  [Tasks]"
    )
    shanghai = serve(fake, tmp_path / "shanghai", timezone="Asia/Shanghai")
    text = await ok(shanghai, "find_tasks", view="today")
    assert text.splitlines()[0] == TODAY_IN_SHANGHAI
    assert task_lines(text)[0].endswith(
        "Pay rent  (due Fri 2026-12-04, today; reminder 2026-12-04 22:30)  [Tasks]"
    )
