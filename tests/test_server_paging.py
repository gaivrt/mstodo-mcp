"""find_tasks read page by page through the real server while the tasks change in between."""

import re
import zlib
from datetime import timedelta

import pytest
from fake_graph import FakeGraph
from server_harness import NOW, at, failed, handle_of, ok, serve, titles, wall

pytestmark = pytest.mark.anyio

TODAY_IN_SHANGHAI = "Today is Fri 2026-12-04 (Asia/Shanghai)."
MORE = re.compile(
    r'\d+ more: call find_tasks again with the same arguments and cursor="(\d+(?:-\d+){2,3})"\.'
)
WAY_OUT = "Call find_tasks again without cursor to start from the first task."


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph(now=NOW)


@pytest.fixture
def tasks(fake) -> str:
    """The default list with "task 1" to "task 7": plain and made a minute apart, so in order."""
    list_id = fake.add_list("Tasks", wellknown="defaultList")
    for number in range(1, 8):
        fake.now = at(f"2026-12-01 09:{number:02}")
        fake.add_task(list_id, f"task {number}")
    fake.now = NOW
    return list_id


@pytest.fixture
def server(fake, tasks, tmp_path):
    return serve(fake, tmp_path)


def cursor_of(listing: str) -> str | None:
    """The cursor that the last line of a find_tasks answer gives, if it gives one."""
    more = MORE.fullmatch(listing.splitlines()[-1])
    return more[1] if more else None


def numbered(first: int, last: int) -> list[str]:
    return [f"task {number}" for number in range(first, last + 1)]


def twins(fake: FakeGraph, name: str, **fields) -> list[str]:
    """A list of five tasks alike in all that the order looks at: their titles by their ids.

    They are made in one second, each at another fraction of it, the last one first.
    """
    list_id = fake.add_list(name)
    made = {}
    for number in range(5):
        fake.now = at("2026-12-02 10:00:00") + timedelta(microseconds=900_000 - 200_000 * number)
        made[fake.add_task(list_id, f"twin {number}", **fields)] = f"twin {number}"
    fake.now = NOW
    in_order = [made[task_id] for task_id in sorted(made)]
    assert in_order not in (sorted(in_order), sorted(in_order, reverse=True))  # ids, not stamps
    return in_order


def drop_fraction(fake: FakeGraph, stamp: str, *names: str) -> None:
    """Graph now gives ``stamp`` of the tasks titled ``names`` to the whole second only."""
    for raw in fake.tasks_in(fake.list_named("Twins")["id"]):
        if raw["title"] in names:
            assert not raw[stamp].endswith(":00.0000000Z")
            raw[stamp] = raw[stamp][:19] + "Z"


# --- the cursor ------------------------------------------------------------------------------


async def test_a_cursor_holds_the_place_of_the_last_task_shown_and_a_checksum_of_its_id(
    fake, tasks, server
):
    first = await ok(server, "find_tasks", limit=3)
    third = fake.tasks_in(tasks)[2]
    # No due date, normal importance, the second it was made in, the checksum: no Graph id.
    made = int(at("2026-12-01 09:03").timestamp())
    cursor = f"3652060-1-{made}-{zlib.crc32(third['id'].encode())}"
    assert first.splitlines()[-2:] == [
        "",
        f'4 more: call find_tasks again with the same arguments and cursor="{cursor}".',
    ]
    assert len(cursor) <= 31


# --- between two pages the tasks change --------------------------------------------------------


async def test_page_two_shows_what_was_next_when_every_task_of_page_one_was_completed(server):
    first = await ok(server, "find_tasks", limit=3)
    assert titles(first) == numbered(1, 3)
    await ok(server, "complete_tasks", tasks=[handle_of(first, title) for title in titles(first)])
    second = await ok(server, "find_tasks", limit=3, cursor=cursor_of(first))
    assert second.splitlines()[1] == '4 tasks, view "open". Showing 1-3.'
    assert titles(second) == numbered(4, 6)
    third = await ok(server, "find_tasks", limit=3, cursor=cursor_of(second))
    assert titles(third) == ["task 7"] and cursor_of(third) is None


async def test_page_two_starts_after_the_last_task_of_page_one_when_only_that_is_deleted(server):
    first = await ok(server, "find_tasks", limit=3)
    await ok(server, "delete_tasks", tasks=[handle_of(first, "task 3")])
    second = await ok(server, "find_tasks", limit=3, cursor=cursor_of(first))
    assert second.splitlines()[1] == '6 tasks, view "open". Showing 3-5.'
    assert titles(second) == numbered(4, 6)


async def test_a_task_added_meanwhile_before_the_cursor_is_not_on_page_two(fake, tasks, server):
    first = await ok(server, "find_tasks", limit=3)
    fake.add_task(tasks, "due tomorrow", dueDateTime=wall("2026-12-05"))  # before all of them
    second = await ok(server, "find_tasks", limit=3, cursor=cursor_of(first))
    assert second.splitlines()[1] == '8 tasks, view "open". Showing 5-7.'
    assert titles(second) == numbered(4, 6)  # and none of those that were next is skipped
    assert titles(await ok(server, "find_tasks", limit=3, cursor=cursor_of(second))) == ["task 7"]


async def test_a_task_of_page_one_that_moved_behind_the_cursor_is_shown_where_it_stands_now(
    server,
):
    """Lowered meanwhile, the first task sorts after all the others: it comes once more, last."""
    first = await ok(server, "find_tasks", limit=3)
    change = {"task": handle_of(first, "task 1"), "importance": "low"}
    await ok(server, "update_tasks", updates=[change])
    rest = await ok(server, "find_tasks", limit=10, cursor=cursor_of(first))
    assert titles(rest) == [*numbered(4, 7), "task 1"]


# --- tasks that the order cannot tell apart but by their ids --------------------------------


async def test_a_page_may_end_among_tasks_made_in_one_second_and_each_is_shown_once(fake, server):
    in_order = twins(fake, "Twins")
    seen, cursor = [], None
    for _ in range(3):
        text = await ok(server, "find_tasks", list="Twins", limit=2, cursor=cursor)
        seen, cursor = seen + titles(text), cursor_of(text)
    assert seen == in_order and cursor is None


async def test_page_two_is_the_same_when_a_stamp_loses_its_fraction_between_the_calls(fake, server):
    in_order = twins(fake, "Twins")
    first = await ok(server, "find_tasks", list="Twins", limit=2)
    second = await ok(server, "find_tasks", list="Twins", limit=2, cursor=cursor_of(first))
    assert titles(first) + titles(second) == in_order[:4]
    # Of the last task of page one and of the first of page two.
    drop_fraction(fake, "createdDateTime", in_order[1], in_order[2])
    assert await ok(server, "find_tasks", list="Twins", limit=2) == first
    assert await ok(server, "find_tasks", list="Twins", limit=2, cursor=cursor_of(first)) == second


async def test_tasks_alike_are_shown_again_only_when_the_last_task_shown_is_gone(fake, server):
    in_order = twins(fake, "Twins")
    first = await ok(server, "find_tasks", list="Twins", limit=2)
    await ok(server, "delete_tasks", tasks=[handle_of(first, in_order[1])])
    rest = await ok(server, "find_tasks", list="Twins", limit=10, cursor=cursor_of(first))
    assert titles(rest) == [in_order[0], *in_order[2:]]  # none skipped: the first comes again


# --- the completed view ------------------------------------------------------------------------


async def test_the_completed_view_pages_by_its_own_order_while_tasks_leave_it(fake, server):
    newest_first = twins(fake, "Twins", status="completed")[::-1]
    first = await ok(server, "find_tasks", view="completed", limit=2)
    assert titles(first) == newest_first[:2]
    assert re.fullmatch(r"\d+-\d+-\d+", cursor_of(first))  # the day, the second, the checksum
    reopened = [handle_of(first, title) for title in titles(first)]
    await ok(server, "complete_tasks", tasks=reopened, reopen=True)
    second = await ok(server, "find_tasks", view="completed", limit=2, cursor=cursor_of(first))
    assert second.splitlines()[1] == '3 tasks, view "completed", days 7. Showing 1-2.'
    assert titles(second) == newest_first[2:4]
    third = await ok(server, "find_tasks", view="completed", limit=2, cursor=cursor_of(second))
    assert titles(third) == newest_first[4:] and cursor_of(third) is None


async def test_page_two_of_the_completed_view_is_the_same_when_a_stamp_loses_its_fraction(
    fake, server
):
    newest_first = twins(fake, "Twins", status="completed")[::-1]
    arguments = {"view": "completed", "limit": 2}
    first = await ok(server, "find_tasks", **arguments)
    second = await ok(server, "find_tasks", **arguments, cursor=cursor_of(first))
    assert titles(first) + titles(second) == newest_first[:4]
    drop_fraction(fake, "lastModifiedDateTime", newest_first[1], newest_first[2])
    assert await ok(server, "find_tasks", **arguments) == first
    assert await ok(server, "find_tasks", **arguments, cursor=cursor_of(first)) == second


# --- cursors that lead nowhere -----------------------------------------------------------------


async def test_a_cursor_does_not_carry_over_between_the_completed_view_and_the_others(fake, server):
    twins(fake, "Twins", status="completed")
    of_open = cursor_of(await ok(server, "find_tasks", limit=3))
    of_completed = cursor_of(await ok(server, "find_tasks", view="completed", limit=2))
    for view, cursor in (("completed", of_open), ("open", of_completed), ("today", of_completed)):
        assert await failed(server, "find_tasks", view=view, cursor=cursor) == (
            f'Error executing tool find_tasks: Cursor "{cursor}" comes from another order: view '
            '"completed" has its own order, and a cursor only works in the order it was made '
            f"in. {WAY_OUT}"
        )


async def test_a_cursor_after_which_nothing_is_left_says_that_there_are_no_more_tasks(server):
    everything = await ok(server, "find_tasks")
    first = await ok(server, "find_tasks", limit=6)
    assert first.splitlines()[-1].startswith("1 more: ")
    await ok(server, "delete_tasks", tasks=[handle_of(everything, "task 7")])
    assert (await ok(server, "find_tasks", limit=6, cursor=cursor_of(first))).splitlines() == [
        TODAY_IN_SHANGHAI,
        '6 tasks, view "open". No more tasks after this cursor.',
    ]
    nothing = await ok(server, "find_tasks", query="nowhere", cursor=cursor_of(first))
    assert nothing.splitlines() == [TODAY_IN_SHANGHAI, 'No tasks, view "open", query "nowhere".']
