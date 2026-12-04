"""update_tasks through the real server: what is sent for a due date and a repetition.

Real Graph was seen to take a recurrence as asked in one shape only, written together with its
due date onto a task that neither repeats nor is due on another day. So each case here states the
line of the answer, the requests that go out after the task was read, whole and in order, and
what a GET shows of the task afterwards. What is refused is in
test_server_update_repeat_refusals.py; a request that fails on the way is in
test_server_update_repeat_failures.py.
"""

import pytest
from fake_graph import FakeGraph
from fake_helpers import kept
from repeat_helpers import CLEAR, MOVED, SAME, changed, outcome, shown, weekly
from server_harness import NOW, handle_of, ok, repeating, seed, serve, wall

pytestmark = pytest.mark.anyio

DENTIST = "Call dentist  (due Fri 2026-12-04, today; reminder 2026-12-04 15:00)  [Tasks]"
PASSPORT = "Renew passport  (low)  [Tasks]"
VEG = "Order veg box  (due Fri 2026-12-04, today; repeats)  [🛒 Groceries]"
EXPENSE = (
    "Submit expense report  (due Wed 2026-12-02, overdue 2d; high; repeats; "
    "reminder 2026-12-02 09:00; note; attachments; #Finance; #Urgent)  [Work]"
)
FRIDAYS = kept("weekly", "2026-12-04", daysOfWeek=["friday"])
MON_WED = kept("weekly", "2026-12-02", daysOfWeek=["monday", "wednesday"])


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


# --- the due date and the rule that the task has already ---------------------------------


@pytest.mark.parametrize(
    ("name", "change", "line", "due", "rule"),
    [
        ("dentist", {"due": "today"}, DENTIST, "2026-12-04", None),
        ("dentist", {"due": "2026-12-04", "repeat": "none"}, DENTIST, "2026-12-04", None),
        ("passport", {"due": "none"}, PASSPORT, None, None),
        ("passport", {"repeat": "none"}, PASSPORT, None, None),
        ("veg", {"due": "2026-12-04"}, VEG, "2026-12-04", FRIDAYS),
        ("veg", {"repeat": "weekly"}, VEG, "2026-12-04", FRIDAYS),
        ("veg", {"due": "today", "repeat": "every week on friday"}, VEG, "2026-12-04", FRIDAYS),
        ("expense", {"repeat": "weekly on wed, mon"}, EXPENSE, "2026-12-02", MON_WED),
    ],
)
async def test_a_task_that_is_as_asked_already_gets_no_request_and_the_answer_says_so(
    fake, ids, server, handles, name, change, line, due, rule
):
    assert await changed(fake, ids, server, handles, name, change) == (
        f"{line}  + {SAME}",
        [],
        (shown(due), rule),
    )


async def test_what_else_the_item_gives_is_sent_without_the_two_that_are_so_already(
    fake, ids, server, handles
):
    change = {"due": "today", "repeat": "weekly", "title": "Veg box", "importance": "high"}
    assert await changed(fake, ids, server, handles, "veg", change) == (
        "Veg box  (due Fri 2026-12-04, today; high; repeats)  [🛒 Groceries]",
        [{"title": "Veg box", "importance": "high"}],
        (shown("2026-12-04"), FRIDAYS),
    )


# --- a task that does not repeat ---------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "change", "line", "patch", "due"),
    [
        (
            "dentist",
            {"due": "+3d"},
            "Call dentist  (due Mon 2026-12-07; reminder 2026-12-04 15:00)  [Tasks]",
            {"dueDateTime": wall("2026-12-07")},
            "2026-12-07",
        ),
        (
            "dentist",
            {"due": "none"},
            "Call dentist  (reminder 2026-12-04 15:00)  [Tasks]",
            CLEAR,
            None,
        ),
        (
            "dentist",
            {"due": "none", "repeat": "none", "importance": "high"},
            "Call dentist  (high; reminder 2026-12-04 15:00)  [Tasks]",
            {"importance": "high"} | CLEAR,
            None,
        ),
        (
            "passport",
            {"due": "tomorrow", "repeat": "none"},
            "Renew passport  (due Sat 2026-12-05, tomorrow; low)  [Tasks]",
            {"dueDateTime": wall("2026-12-05")},
            "2026-12-05",
        ),
    ],
)
async def test_a_plain_task_gets_or_loses_its_due_date_in_one_request(
    fake, ids, server, handles, name, change, line, patch, due
):
    assert await changed(fake, ids, server, handles, name, change) == (
        line,
        [patch],
        (shown(due), None),
    )


@pytest.mark.parametrize(
    ("name", "change", "line", "patch", "due", "rule"),
    [
        (  # no due date: the first day of the rule from today on, which nobody need be told
            "passport",
            {"repeat": "every 2 weeks on mon"},
            "Renew passport  (due Mon 2026-12-07; low; repeats)  [Tasks]",
            weekly("2026-12-07", "monday", interval=2),
            "2026-12-07",
            kept("weekly", "2026-12-07", interval=2, daysOfWeek=["monday"]),
        ),
        (
            "passport",
            {"repeat": "daily"},
            "Renew passport  (due Fri 2026-12-04, today; low; repeats)  [Tasks]",
            repeating("2026-12-04"),
            "2026-12-04",
            kept("daily", "2026-12-04"),
        ),
        (  # the due date that it has
            "milk",
            {"repeat": "weekly"},
            "Buy oat milk  (due Sat 2026-12-05, tomorrow; repeats)  [🛒 Groceries]",
            weekly("2026-12-05", "saturday"),
            "2026-12-05",
            kept("weekly", "2026-12-05", daysOfWeek=["saturday"]),
        ),
        (
            "dentist",
            {"due": "today", "repeat": "monthly"},
            "Call dentist  (due Fri 2026-12-04, today; repeats; reminder 2026-12-04 15:00)"
            "  [Tasks]",
            repeating("2026-12-04", "absoluteMonthly", dayOfMonth=4),
            "2026-12-04",
            kept("absoluteMonthly", "2026-12-04", dayOfMonth=4),
        ),
        (
            "passport",
            {"due": "2027-01-15", "repeat": "yearly", "title": "Renew the passport"},
            "Renew the passport  (due Fri 2027-01-15; low; repeats)  [Tasks]",
            {"title": "Renew the passport"}
            | repeating("2027-01-15", "absoluteYearly", dayOfMonth=15, month=1),
            "2027-01-15",
            kept("absoluteYearly", "2027-01-15", dayOfMonth=15, month=1),
        ),
        (  # a date that the rule does not name: its first day after it, and the answer says so
            "passport",
            {"due": "tomorrow", "repeat": "weekly on thu, mon"},
            "Renew passport  (due Mon 2026-12-07; low; repeats)  [Tasks]"
            f"  + {MOVED.format('Mon 2026-12-07')}",
            weekly("2026-12-07", "monday", "thursday"),
            "2026-12-07",
            kept("weekly", "2026-12-07", daysOfWeek=["monday", "thursday"]),
        ),
    ],
)
async def test_a_rule_goes_onto_a_plain_task_with_its_due_date_in_one_request(
    fake, ids, server, handles, name, change, line, patch, due, rule
):
    """The task has no due date, or the very one that the rule is to run from."""
    assert await changed(fake, ids, server, handles, name, change) == (
        line,
        [patch],
        (shown(due), rule),
    )


@pytest.mark.parametrize(
    ("name", "change", "line", "patch", "due", "rule"),
    [
        (
            "dentist",
            {"due": "2026-12-10", "repeat": "monthly"},
            "Call dentist  (due Thu 2026-12-10; repeats; reminder 2026-12-04 15:00)  [Tasks]",
            repeating("2026-12-10", "absoluteMonthly", dayOfMonth=10),
            "2026-12-10",
            kept("absoluteMonthly", "2026-12-10", dayOfMonth=10),
        ),
        (  # the rule moves the date that the task had
            "dentist",
            {"repeat": "weekly on mon"},
            "Call dentist  (due Mon 2026-12-07; repeats; reminder 2026-12-04 15:00)  [Tasks]"
            f"  + {MOVED.format('Mon 2026-12-07')}",
            weekly("2026-12-07", "monday"),
            "2026-12-07",
            kept("weekly", "2026-12-07", daysOfWeek=["monday"]),
        ),
        (  # what else the item gives travels with the request that writes the rule
            "milk",
            {"due": "today", "repeat": "every 3 days", "importance": "high"},
            "Buy oat milk  (due Fri 2026-12-04, today; high; repeats)  [🛒 Groceries]",
            {"importance": "high"} | repeating("2026-12-04", interval=3),
            "2026-12-04",
            kept("daily", "2026-12-04", interval=3),
        ),
    ],
)
async def test_a_plain_task_due_on_another_day_is_cleared_before_the_rule_is_written(
    fake, ids, server, handles, name, change, line, patch, due, rule
):
    """Onto a task due on another day Graph wrote the rule and kept a date of its own."""
    assert await changed(fake, ids, server, handles, name, change) == (
        line,
        [CLEAR, patch],
        (shown(due), rule),
    )


# --- a task that repeats -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "change", "line", "patches", "due"),
    [
        (  # the due date stays
            "veg",
            {"repeat": "none"},
            "Order veg box  (due Fri 2026-12-04, today)  [🛒 Groceries]",
            [{"recurrence": None}],
            "2026-12-04",
        ),
        (
            "veg",
            {"due": "today", "repeat": "none"},
            "Order veg box  (due Fri 2026-12-04, today)  [🛒 Groceries]",
            [{"recurrence": None}],
            "2026-12-04",
        ),
        (
            "expense",
            {"repeat": "none", "importance": "low"},
            "Submit expense report  (due Wed 2026-12-02, overdue 2d; low; "
            "reminder 2026-12-02 09:00; note; attachments; #Finance; #Urgent)  [Work]",
            [{"importance": "low", "recurrence": None}],
            "2026-12-02",
        ),
        (  # without its due date: Graph takes the recurrence away with it
            "veg",
            {"due": "none", "repeat": "none"},
            "Order veg box  [🛒 Groceries]",
            [CLEAR],
            None,
        ),
        (  # another date: taken as asked only once the task repeats no more
            "veg",
            {"due": "2026-12-09", "repeat": "none", "title": "Veg box"},
            "Veg box  (due Wed 2026-12-09)  [🛒 Groceries]",
            [CLEAR, {"title": "Veg box", "dueDateTime": wall("2026-12-09")}],
            "2026-12-09",
        ),
    ],
)
async def test_a_repetition_is_ended_in_the_way_that_leaves_the_due_date_asked_for(
    fake, ids, server, handles, name, change, line, patches, due
):
    assert await changed(fake, ids, server, handles, name, change) == (
        line,
        patches,
        (shown(due), None),
    )


@pytest.mark.parametrize(
    ("name", "change", "line", "patch", "due", "rule"),
    [
        (
            "veg",
            {"repeat": "daily"},
            VEG,
            repeating("2026-12-04"),
            "2026-12-04",
            kept("daily", "2026-12-04"),
        ),
        (  # a rule that does not name the day the task is due on moves it, and the answer says so
            "veg",
            {"repeat": "weekly on tue, sat"},
            "Order veg box  (due Sat 2026-12-05, tomorrow; repeats)  [🛒 Groceries]"
            f"  + {MOVED.format('Sat 2026-12-05')}",
            weekly("2026-12-05", "tuesday", "saturday"),
            "2026-12-05",
            kept("weekly", "2026-12-05", daysOfWeek=["tuesday", "saturday"]),
        ),
        (
            "veg",
            {"due": "2026-12-11", "repeat": "every 2 weeks", "title": "Veg box"},
            "Veg box  (due Fri 2026-12-11; repeats)  [🛒 Groceries]",
            {"title": "Veg box"} | weekly("2026-12-11", "friday", interval=2),
            "2026-12-11",
            kept("weekly", "2026-12-11", interval=2, daysOfWeek=["friday"]),
        ),
        (  # only the date: the task keeps its rule, whose one day follows the date
            "veg",
            {"due": "2026-12-09"},
            "Order veg box  (due Wed 2026-12-09; repeats)  [🛒 Groceries]",
            weekly("2026-12-09", "wednesday"),
            "2026-12-09",
            kept("weekly", "2026-12-09", daysOfWeek=["wednesday"]),
        ),
        (  # several days stay, and the date moves onto the first of them
            "expense",
            {"due": "2026-12-03"},
            "Submit expense report  (due Mon 2026-12-07; high; repeats; "
            "reminder 2026-12-02 09:00; note; attachments; #Finance; #Urgent)  [Work]"
            f"  + {MOVED.format('Mon 2026-12-07')}",
            weekly("2026-12-07", "monday", "wednesday"),
            "2026-12-07",
            kept("weekly", "2026-12-07", daysOfWeek=["monday", "wednesday"]),
        ),
    ],
)
async def test_a_repeating_task_is_cleared_before_a_rule_is_written_with_its_due_date(
    fake, ids, server, handles, name, change, line, patch, due, rule
):
    """A new rule, or its own from another date.

    Written onto the task as it was, Graph held another due date than the one sent with it.
    """
    assert await changed(fake, ids, server, handles, name, change) == (
        line,
        [CLEAR, patch],
        (shown(due), rule),
    )


@pytest.mark.parametrize(
    ("held", "due", "patch", "day", "rule"),
    [
        (
            repeating("2026-12-04", interval=2),
            "2026-12-09",
            repeating("2026-12-09", interval=2),
            "Wed 2026-12-09",
            kept("daily", "2026-12-09", interval=2),
        ),
        (  # the one day of a weekly rule follows the date
            repeating("2026-12-04", "weekly", interval=3, daysOfWeek=["friday"]),
            "2026-12-09",
            weekly("2026-12-09", "wednesday", interval=3),
            "Wed 2026-12-09",
            kept("weekly", "2026-12-09", interval=3, daysOfWeek=["wednesday"]),
        ),
        (  # several days stay, with the day that its weeks begin on
            repeating(
                "2026-12-07",
                "weekly",
                interval=2,
                daysOfWeek=["monday", "thursday"],
                firstDayOfWeek="monday",
            ),
            "2026-12-08",
            repeating(
                "2026-12-10",
                "weekly",
                interval=2,
                daysOfWeek=["monday", "thursday"],
                firstDayOfWeek="monday",
            ),
            "Thu 2026-12-10",
            kept(
                "weekly",
                "2026-12-10",
                interval=2,
                daysOfWeek=["monday", "thursday"],
                firstDayOfWeek="monday",
            ),
        ),
        (  # the day of the month follows the date
            repeating("2026-12-04", "absoluteMonthly", interval=6, dayOfMonth=4),
            "2026-12-15",
            repeating("2026-12-15", "absoluteMonthly", interval=6, dayOfMonth=15),
            "Tue 2026-12-15",
            kept("absoluteMonthly", "2026-12-15", interval=6, dayOfMonth=15),
        ),
        (  # and so do the day and the month of a yearly rule
            repeating("2026-12-04", "absoluteYearly", dayOfMonth=4, month=12),
            "2027-01-15",
            repeating("2027-01-15", "absoluteYearly", dayOfMonth=15, month=1),
            "Fri 2027-01-15",
            kept("absoluteYearly", "2027-01-15", dayOfMonth=15, month=1),
        ),
    ],
)
async def test_a_new_due_date_alone_keeps_the_kind_and_the_interval_of_the_rule(
    fake, ids, server, held, due, patch, day, rule
):
    task_id = fake.add_task(ids.default, "Water the plants", **held)
    handle = handle_of(await ok(server, "find_tasks"), "Water the plants")
    path = f"/me/todo/lists/{ids.default}/tasks/{task_id}"
    moved = f"  + {MOVED.format(day)}" if day[4:] != due else ""
    assert await outcome(fake, server, handle, path, {"due": due}) == (
        f"Water the plants  (due {day}; repeats)  [Tasks]{moved}",
        [CLEAR, patch],
        (shown(day[4:]), rule),
    )
