"""Which tasks a find_tasks call matches, their order and their paging: pure functions."""

from datetime import date, datetime, timedelta

import pytest
from server_harness import SHANGHAI, TODAY, make_task

from mstodo_mcp.query import paginate, select


def day(offset: int) -> date:
    return TODAY + timedelta(days=offset)


def morning(day_of_november: int) -> datetime:
    return datetime(2026, 11, day_of_november, 9, 0, tzinfo=SHANGHAI)


def names(tasks) -> list[str]:
    return [task.title for task in tasks]


# --- views -------------------------------------------------------------------------------

SPREAD = [
    make_task("no due date"),
    make_task("yesterday", due=day(-1)),
    make_task("today", due=day(0)),
    make_task("tomorrow", due=day(1)),
    make_task("in a week", due=day(7)),
    make_task("in eight days", due=day(8)),
    make_task("starred", importance="high"),
    make_task("done", status="completed", completed=day(-1), due=day(0), importance="high"),
]


@pytest.mark.parametrize(
    ("view", "expected"),
    [
        ("open", set(names(SPREAD)) - {"done"}),
        ("today", {"yesterday", "today"}),
        ("overdue", {"yesterday"}),
        ("upcoming", {"tomorrow", "in a week"}),
        ("important", {"starred"}),
        ("completed", {"done"}),
    ],
)
def test_each_view_selects_its_tasks(view, expected):
    assert set(names(select(SPREAD, view=view, today=TODAY))) == expected


@pytest.mark.parametrize(
    ("days", "expected"),
    [
        (1, {"tomorrow"}),
        (7, {"tomorrow", "in a week"}),
        (8, {"tomorrow", "in a week", "in eight days"}),
    ],
)
def test_upcoming_window_ends_after_the_given_number_of_days(days, expected):
    assert set(names(select(SPREAD, view="upcoming", today=TODAY, days=days))) == expected


FINISHED = [
    make_task("today", status="completed", completed=day(0)),
    make_task("yesterday", status="completed", completed=day(-1)),
    make_task("a week ago", status="completed", completed=day(-7)),
    make_task("eight days ago", status="completed", completed=day(-8)),
    make_task("ten years ago", status="completed", completed=day(-3650)),
    make_task("no completion date", status="completed"),  # Graph's filter would leave it out too
    make_task("open", due=day(-1)),
]


@pytest.mark.parametrize(
    ("days", "expected"),
    [
        (1, {"today", "yesterday"}),
        (7, {"today", "yesterday", "a week ago"}),
        (8, {"today", "yesterday", "a week ago", "eight days ago"}),
        (3649, {"today", "yesterday", "a week ago", "eight days ago"}),
        (3650, {"today", "yesterday", "a week ago", "eight days ago", "ten years ago"}),
    ],
)
def test_completed_window_starts_the_given_number_of_days_back(days, expected):
    assert set(names(select(FINISHED, view="completed", today=TODAY, days=days))) == expected


def test_the_completed_view_looks_a_week_back_unless_told_otherwise():
    found = select(FINISHED, view="completed", today=TODAY)
    assert names(found) == ["today", "yesterday", "a week ago"]  # newest first, as before


@pytest.mark.parametrize("status", ["notStarted", "inProgress", "waitingOnOthers", "deferred"])
def test_every_status_but_completed_counts_as_open(status):
    task = make_task(status=status, due=day(0), importance="high")
    for view in ("open", "today", "important"):
        assert select([task], view=view, today=TODAY) == [task]
    assert select([task], view="completed", today=TODAY) == []


def test_unknown_view_is_rejected_with_the_accepted_ones():
    with pytest.raises(ValueError, match="open, today, overdue, upcoming, important, completed"):
        select(SPREAD, view="someday", today=TODAY)


# --- order -------------------------------------------------------------------------------


def test_open_views_sort_by_due_date_then_importance_then_creation():
    tasks = [
        make_task("no due date, low", importance="low"),
        make_task("no due date, high", importance="high"),
        make_task("later", due=day(3)),
        make_task("soon, newer", due=day(1), created=morning(2)),
        make_task("soon, low", due=day(1), importance="low"),
        make_task("soon, older", due=day(1), created=morning(1)),
        make_task("soon, high", due=day(1), importance="high", created=morning(3)),
        make_task("overdue", due=day(-2), importance="low"),
    ]
    assert names(select(tasks, view="open", today=TODAY)) == [
        "overdue",
        "soon, high",
        "soon, older",
        "soon, newer",
        "soon, low",
        "later",
        "no due date, high",
        "no due date, low",
    ]


def test_completed_view_sorts_by_completion_then_modification_newest_first():
    tasks = [
        make_task("long ago", status="completed", completed=day(-5), modified=morning(30)),
        make_task("yesterday, edited first", status="completed", completed=day(-1)),
        make_task(
            "yesterday, edited last", status="completed", completed=day(-1), modified=morning(2)
        ),
    ]
    assert names(select(tasks, view="completed", today=TODAY)) == [
        "yesterday, edited last",
        "yesterday, edited first",
        "long ago",
    ]


@pytest.mark.parametrize("view", ["open", "completed"])
def test_order_of_equal_tasks_does_not_depend_on_the_order_they_arrive_in(view):
    state = {"status": "completed", "completed": day(0)} if view == "completed" else {}
    one, two = make_task("one", id="1", **state), make_task("two", id="2", **state)
    forwards = select([one, two], view=view, today=TODAY)
    assert forwards == select([two, one], view=view, today=TODAY)
    assert set(names(forwards)) == {"one", "two"}


# --- search and category ---------------------------------------------------------------------

# Equal in everything the order looks at but the id, so results keep this order.
REPORT = make_task(
    "Submit expense report", id="1", note="Ask Dana.\nCost centre 42", categories=("Finance",)
)
SLIDES = make_task("Prepare slides", id="2", categories=("Finance", "Q4 Review"))
DENTIST = make_task("Call dentist", id="3", note="Report the broken filling")
SEARCHABLE = [REPORT, SLIDES, DENTIST]


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ([], [REPORT, SLIDES, DENTIST]),
        (["report"], [REPORT, DENTIST]),  # in a title, in a note
        (["REPORT"], [REPORT, DENTIST]),  # whatever the case
        (["port"], [REPORT, DENTIST]),  # any part of a word
        (["finance"], [REPORT, SLIDES]),  # in a category
        (["#finance"], [REPORT, SLIDES]),  # a category as it is shown, with its hash
        (["#FIN"], [REPORT, SLIDES]),
        (["#review"], []),  # the hash stands before the category, not before each of its words
        (["q4"], [SLIDES]),
        (["expense", "dana", "finance"], [REPORT]),  # each word somewhere: title, note, category
        (["report", "slides"], []),  # all words, not any
        (["dana.cost"], []),  # a word never spans two lines or two fields
    ],
)
def test_search_needs_every_word_in_title_note_or_categories(words, expected):
    assert select(SEARCHABLE, view="open", today=TODAY, words=words) == expected


@pytest.mark.parametrize(
    ("category", "expected"),
    [
        ("Finance", [REPORT, SLIDES]),
        ("finance", [REPORT, SLIDES]),
        ("q4 review", [SLIDES]),
        ("fin", []),  # the whole category, not a part of it
        ("Travel", []),
        ("#Finance", [REPORT, SLIDES]),  # as a task line shows it
        ("#q4 REVIEW", [SLIDES]),
        ("##Finance", []),  # one hash is the one that was shown, a second is part of a name
        ("#fin", []),
    ],
)
def test_category_filter_is_exact_but_ignores_case(category, expected):
    assert select(SEARCHABLE, view="open", today=TODAY, category=category) == expected


def test_a_hash_that_belongs_to_a_title_or_to_the_name_of_a_category_is_found_as_before():
    ticket = make_task("Fix #123 in the importer", id="4")
    tagged = make_task("Tagged", id="5", categories=("#idea",))  # shown as ##idea
    tasks = [*SEARCHABLE, ticket, tagged]
    assert select(tasks, view="open", today=TODAY, words=["#123"]) == [ticket]
    assert select(tasks, view="open", today=TODAY, words=["#idea"]) == [tagged]
    for name in ("#idea", "##IDEA"):  # its name, and what is shown for it
        assert select(tasks, view="open", today=TODAY, category=name) == [tagged]
    assert select(tasks, view="open", today=TODAY, category="idea") == []


def test_view_search_and_category_combine():
    found = select(SEARCHABLE, view="open", today=TODAY, words=["report"], category="finance")
    assert found == [REPORT]


# --- paging ----------------------------------------------------------------------------------


def minute(number: int) -> datetime:
    return morning(1) + timedelta(minutes=number)


# Neither due nor starred and made a minute apart, so they stand in the order they were made in.
EIGHT = [make_task(f"task {n}", created=minute(n)) for n in range(8)]
# Of the third: no due date, normal importance, made at 09:02, then the checksum of its id.
THIRD = "3652060-1-1793494920-3099106039"
SIXTH = "3652060-1-1793495100-651956052"
# Completed a day apart and last changed a day apart, the newest first.
DONE = [
    make_task(f"done {n}", status="completed", completed=day(-n), modified=morning(30 - n))
    for n in range(5)
]
SECOND_DONE = "739953-1795914000-901436927"  # completed 12-03, changed 11-29 09:00, the checksum
WAY_OUT = "Call find_tasks again without cursor to start from the first task."


def test_paginate_returns_the_page_where_it_starts_and_the_cursor_of_the_page_after_it():
    assert select(reversed(EIGHT), view="open", today=TODAY) == EIGHT
    assert paginate(EIGHT, "open", 3) == (EIGHT[:3], 0, THIRD)
    assert paginate(EIGHT, "open", 3, THIRD) == (EIGHT[3:6], 3, SIXTH)
    assert paginate(EIGHT, "open", 3, f" {SIXTH} ") == (EIGHT[6:], 6, None)  # the last page
    assert paginate(EIGHT, "open", 8) == (EIGHT, 0, None)
    assert paginate(EIGHT, "today", 50, THIRD) == (EIGHT[3:], 3, None)  # every open view alike


def test_paginate_of_nothing_is_an_empty_first_page():
    assert paginate([], "open", 50) == ([], 0, None)
    assert paginate([], "completed", 50) == ([], 0, None)


def test_a_cursor_after_which_nothing_is_left_gives_an_empty_page():
    assert paginate(EIGHT[:6], "open", 3, SIXTH) == ([], 6, None)  # the last two went meanwhile
    assert paginate(EIGHT[:2], "open", 3, SIXTH) == ([], 2, None)  # and the sixth with them
    assert paginate([], "open", 3, SIXTH) == ([], 0, None)


def test_a_cursor_whose_task_is_gone_leads_to_the_first_task_at_or_after_its_place():
    left = EIGHT[:2] + EIGHT[3:]  # without the third, which the cursor was made from
    assert paginate(left, "open", 3, THIRD) == (EIGHT[3:6], 2, SIXTH)
    assert paginate(EIGHT[5:], "open", 3, THIRD) == (EIGHT[5:], 0, None)  # nor any before it


def test_a_cursor_whose_task_stands_elsewhere_now_still_names_the_place_it_was_made_at():
    """The third was starred after page one: it is no longer the task the cursor was made from."""
    starred = make_task("task 2", created=minute(2), importance="high")
    now = select([*EIGHT[:2], starred, *EIGHT[3:]], view="open", today=TODAY)
    assert now == [starred, *EIGHT[:2], *EIGHT[3:]]
    assert paginate(now, "open", 3, THIRD) == (EIGHT[3:6], 3, SIXTH)


def test_a_task_that_comes_to_stand_before_the_cursor_is_not_on_the_next_page():
    early = make_task("made first", created=minute(-60))
    urgent = make_task("due tomorrow", due=day(1))
    now = select([*EIGHT, early, urgent], view="open", today=TODAY)
    assert now == [urgent, early, *EIGHT]
    assert paginate(now, "open", 3, THIRD) == (EIGHT[3:6], 5, SIXTH)


def test_a_page_may_end_among_tasks_that_stand_in_the_same_place():
    """Alike in all that the order looks at but the id: one due date, made in one second."""
    twins = [make_task(f"twin {n}", id=f"twin-{n}", due=day(1)) for n in range(5)]
    assert select(reversed(twins), view="open", today=TODAY) == twins
    first, _, cursor = paginate(twins, "open", 2)
    assert first == twins[:2]
    assert paginate(twins, "open", 2, cursor)[:2] == (twins[2:4], 2)  # right after the second
    # Gone, the second cannot tell which of its equals were shown: they are shown once more.
    left = [twins[0], *twins[2:]]
    assert paginate(left, "open", 2, cursor)[:2] == ([twins[0], twins[2]], 0)
    assert paginate(left, "open", 9, cursor)[0] == left  # and none of them is skipped


def test_times_count_to_the_whole_second_in_the_order_and_in_the_cursor():
    """Graph gives a stamp with its fraction in one answer and without it in the next."""
    late, early = morning(1).replace(microsecond=900_000), morning(1).replace(microsecond=100_000)
    one, two = make_task("one", id="1", created=late), make_task("two", id="2", created=early)
    after = make_task("after", id="0", created=morning(1) + timedelta(seconds=1))
    assert select([after, two, one], view="open", today=TODAY) == [one, two, after]
    whole = make_task("one", id="1", created=morning(1))  # the first without its fraction
    assert paginate([one, two, after], "open", 1)[2] == paginate([whole, two, after], "open", 1)[2]
    done = {"status": "completed", "completed": day(-1)}
    one, two = make_task(id="1", **done, modified=late), make_task(id="2", **done, modified=early)
    assert select([one, two], view="completed", today=TODAY) == [two, one]
    whole = make_task(id="2", **done, modified=morning(1))
    assert paginate([two, one], "completed", 1)[2] == paginate([whole, one], "completed", 1)[2]


def test_the_completed_view_pages_in_its_own_order_with_a_cursor_of_its_own():
    assert select(reversed(DONE), view="completed", today=TODAY) == DONE
    assert paginate(DONE, "completed", 2) == (DONE[:2], 0, SECOND_DONE)
    assert paginate(DONE, "completed", 2, SECOND_DONE)[:2] == (DONE[2:4], 2)
    left = [DONE[0], *DONE[2:]]  # the second was reopened meanwhile
    assert paginate(left, "completed", 2, SECOND_DONE)[:2] == (DONE[2:4], 1)
    assert paginate(DONE[:2], "completed", 2, SECOND_DONE) == ([], 2, None)
    newer = make_task("just done", status="completed", completed=day(0), modified=morning(30))
    assert paginate([newer, *DONE], "completed", 2, SECOND_DONE)[:2] == (DONE[2:4], 3)


@pytest.mark.parametrize(
    "cursor",
    ["50", "abc", "-1", "1.5", "", " ", "3x", "1-2", "1-2-3-4-5", "1--2-3", "1-2-3-", "1-2-3-x"]
    + ["٣-1-2", "12345678901-1-1-1", f"{THIRD}-", THIRD.replace("-", " ")],
)
def test_a_cursor_that_cannot_be_read_is_refused_with_the_way_out(cursor):
    for view in ("open", "completed"):
        with pytest.raises(ValueError) as refused:
            paginate(EIGHT, view, 3, cursor)
        assert str(refused.value) == (
            f'Cursor "{cursor}" cannot be read: it is not a cursor from the last line of a '
            f"find_tasks answer. {WAY_OUT}"
        )


@pytest.mark.parametrize(
    ("view", "cursor"), [("completed", THIRD), ("open", SECOND_DONE), ("upcoming", SECOND_DONE)]
)
def test_a_cursor_of_the_other_order_is_refused_with_the_way_out(view, cursor):
    with pytest.raises(ValueError) as refused:
        paginate(DONE if view == "completed" else EIGHT, view, 3, cursor)
    assert str(refused.value) == (
        f'Cursor "{cursor}" comes from another order: view "completed" has its own order, and '
        f"a cursor only works in the order it was made in. {WAY_OUT}"
    )
