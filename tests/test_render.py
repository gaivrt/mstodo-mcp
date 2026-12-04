"""The text of the three tool results, recurrence phrases and the html-to-text conversion."""

from datetime import date, datetime, timedelta

import pytest
from server_harness import SHANGHAI, TODAY, make_task

from mstodo_mcp import render
from mstodo_mcp.model import Attachment, Link, Step, TaskDetails, TaskList, html_to_text


def day(offset: int) -> date:
    return TODAY + timedelta(days=offset)


def clock(day_of_december: int, hour: int) -> datetime:
    return datetime(2026, 12, day_of_december, hour, 0, tzinfo=SHANGHAI)


def recurring(**pattern) -> dict:
    """The recurrence of a task that repeats by ``pattern`` without an end."""
    return {"pattern": pattern, "range": {"type": "noEnd", "startDate": "2026-12-04"}}


def a_list(name: str, list_id: str = "", **flags) -> TaskList:
    plain = {"wellknown": "none", "is_shared": False, "is_owner": True}
    return TaskList(id=list_id or f"id-{name}", name=name, **(plain | flags))


# --- list_lists --------------------------------------------------------------------------


def test_lists_show_one_line_each_with_their_flags():
    lists = [
        a_list("Tasks", wellknown="defaultList"),
        a_list("Work"),
        a_list("Groceries", is_shared=True),
        a_list("Flagged Emails", wellknown="flaggedEmails"),
        a_list("Team board", is_shared=True, is_owner=False),
    ]
    assert render.list_lists(lists) == (
        "5 lists:\n"
        "Tasks  (default)\n"
        "Work\n"
        "Groceries  (shared)\n"
        "Flagged Emails  (flagged emails)\n"
        "Team board  (shared, not owner)"
    )


def test_lists_that_share_a_name_show_their_ids():
    lists = [a_list("Work", "id-1"), a_list("work", "id-2", is_shared=True), a_list("Home", "id-3")]
    assert render.list_lists(lists).splitlines() == [
        "3 lists:",
        "Work  (id: id-1)",
        "work  (shared, id: id-2)",
        "Home",
    ]


def test_a_single_list_is_counted_in_the_singular():
    assert render.list_lists([a_list("Tasks")]) == "1 list:\nTasks"


# --- find_tasks: one line per task -------------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "attributes"),
    [
        ({}, None),
        ({"due": day(-2)}, "(due Wed 2026-12-02, overdue 2d)"),
        ({"due": day(0)}, "(due Fri 2026-12-04, today)"),
        ({"due": day(1)}, "(due Sat 2026-12-05, tomorrow)"),
        ({"due": day(2)}, "(due Sun 2026-12-06)"),
        (
            {"status": "completed", "completed": day(-1), "due": day(-2)},
            "(due Wed 2026-12-02; completed 2026-12-03)",
        ),
        ({"importance": "high"}, "(high)"),
        ({"importance": "low"}, "(low)"),
        ({"status": "inProgress"}, "(in progress)"),
        ({"status": "waitingOnOthers"}, "(waiting on others)"),
        ({"status": "deferred"}, "(deferred)"),
        ({"recurrence": recurring(type="daily", interval=1)}, "(repeats)"),
        ({"reminder": clock(4, 15)}, "(reminder 2026-12-04 15:00)"),
        ({"note": "Bring the forms"}, "(note)"),
        ({"has_attachments": True}, "(attachments)"),
        ({"categories": ("Finance", "Urgent")}, "(#Finance; #Urgent)"),
    ],
)
def test_task_line_shows_each_attribute_only_when_it_applies(fields, attributes):
    line = render.task_line("hcjj4", make_task("Pay rent", **fields), TODAY)
    assert line == "  ".join(filter(None, ["hcjj4", "Pay rent", attributes, "[Tasks]"]))


def test_task_line_keeps_the_attributes_in_a_fixed_order():
    task = make_task(
        "Submit expense report",
        list_name="Work",
        categories=("Finance", "Urgent"),
        has_attachments=True,
        note="Receipts are in the shared folder.",
        reminder=clock(2, 9),
        recurrence=recurring(type="weekly", interval=1, daysOfWeek=["monday"]),
        status="inProgress",
        importance="high",
        due=day(-2),
    )
    assert render.task_line("hcjj4", task, TODAY) == (
        "hcjj4  Submit expense report  (due Wed 2026-12-02, overdue 2d; high; in progress; "
        "repeats; reminder 2026-12-02 09:00; note; attachments; #Finance; #Urgent)  [Work]"
    )
    assert render.task_line("hcjj4", task, TODAY, show_list=False).endswith("#Urgent)")


# --- find_tasks: the whole result --------------------------------------------------------

THREE = [
    make_task("Submit expense report", list_name="Work", due=day(-2), importance="high", note="x"),
    make_task("Call dentist", due=day(0), reminder=clock(4, 15)),
    make_task("Water plants", list_name="Home", due=day(0), recurrence=recurring(type="daily")),
]
HANDLES = ["hcjj4", "k3m9p", "q7wxz"]
SHOWN = {"today": TODAY, "zone": "Asia/Shanghai", "show_list": True}
LAST_PAGE = SHOWN | {"cursor": None}
CURSOR = "739953-0-1793494920-3099106039"  # as query.paginate makes them


def test_find_tasks_states_today_then_the_count_then_the_tasks():
    text = render.find_tasks(
        THREE, HANDLES, filters={"view": "today"}, total=3, start=0, **LAST_PAGE
    )
    assert text == (
        "Today is Fri 2026-12-04 (Asia/Shanghai).\n"
        '3 tasks, view "today".\n'
        "\n"
        "hcjj4  Submit expense report  (due Wed 2026-12-02, overdue 2d; high; note)  [Work]\n"
        "k3m9p  Call dentist  (due Fri 2026-12-04, today; reminder 2026-12-04 15:00)  [Tasks]\n"
        "q7wxz  Water plants  (due Fri 2026-12-04, today; repeats)  [Home]"
    )


def test_find_tasks_echoes_every_filter_and_points_at_the_next_page():
    filters = {"view": "open", "list": "Work", "query": "report", "category": "Finance"}
    shown = SHOWN | {"show_list": False, "cursor": CURSOR}
    text = render.find_tasks(THREE, HANDLES, filters=filters, total=120, start=0, **shown)
    lines = text.splitlines()
    assert lines[1] == (
        '120 tasks, view "open", list "Work", query "report", category "Finance". Showing 1-3.'
    )
    assert lines[3] == "hcjj4  Submit expense report  (due Wed 2026-12-02, overdue 2d; high; note)"
    assert lines[-2:] == [
        "",
        f'117 more: call find_tasks again with the same arguments and cursor="{CURSOR}".',
    ]


def test_find_tasks_last_page_has_no_footer():
    text = render.find_tasks(
        THREE, HANDLES, filters={"view": "open"}, total=53, start=50, **LAST_PAGE
    )
    assert text.splitlines()[1] == '53 tasks, view "open". Showing 51-53.'
    assert "more:" not in text
    assert text.splitlines()[-1].startswith("q7wxz  Water plants")


def test_find_tasks_without_matches_is_two_lines():
    filters = {"view": "upcoming", "days": 14, "category": "Finance"}
    text = render.find_tasks([], [], filters=filters, total=0, start=0, **LAST_PAGE)
    assert text.splitlines() == [
        "Today is Fri 2026-12-04 (Asia/Shanghai).",
        'No tasks, view "upcoming", days 14, category "Finance".',
    ]


def test_find_tasks_says_that_no_more_tasks_come_after_a_cursor_at_the_end():
    text = render.find_tasks([], [], filters={"view": "open"}, total=8, start=8, **LAST_PAGE)
    assert text.splitlines() == [
        "Today is Fri 2026-12-04 (Asia/Shanghai).",
        '8 tasks, view "open". No more tasks after this cursor.',
    ]


def test_find_tasks_counts_one_task_in_the_singular():
    text = render.find_tasks(
        THREE[:1], HANDLES[:1], filters={"view": "open"}, total=1, start=0, **LAST_PAGE
    )
    assert text.splitlines()[1] == '1 task, view "open".'


# --- recurrence in words -----------------------------------------------------------------


def every(kind: str, interval: int = 1, **fields) -> dict:
    return {"type": kind, "interval": interval, **fields}


# What Graph adds to every pattern, whatever its kind.
UNUSED = {"month": 0, "dayOfMonth": 0, "index": "first", "firstDayOfWeek": "sunday"}
FIRST_MONDAY = every("relativeMonthly", index="first", daysOfWeek=["monday"])
LAST_FRIDAY = every("relativeYearly", index="last", daysOfWeek=["friday"], month=11)


@pytest.mark.parametrize(
    ("pattern", "phrase"),
    [
        (every("daily"), "every day"),
        (every("daily", 3), "every 3 days"),
        ({"type": "daily"}, "every day"),
        (every("weekly", daysOfWeek=["monday", "wednesday"]), "every week on Mon, Wed"),
        (every("weekly", 2, daysOfWeek=["monday"]), "every 2 weeks on Mon"),
        (every("weekly", daysOfWeek=["sunday", "tuesday"]), "every week on Tue, Sun"),
        (UNUSED | every("weekly", daysOfWeek=["friday"]), "every week on Fri"),
        (UNUSED | every("daily", daysOfWeek=[]), "every day"),
        (every("absoluteMonthly", dayOfMonth=15), "every month on day 15"),
        (every("absoluteMonthly", 3, dayOfMonth=1), "every 3 months on day 1"),
        (every("absoluteYearly", month=12, dayOfMonth=4), "every year on Dec 4"),
        (every("absoluteYearly", 2, month=2, dayOfMonth=29), "every 2 years on Feb 29"),
        (FIRST_MONDAY, "every month on the first Mon"),
        (LAST_FRIDAY, "every year on the last Fri of Nov"),
        (every("hourly"), "on a custom schedule"),
    ],
)
def test_recurrence_reads_as_plain_words(pattern, phrase):
    assert render.repeats(pattern) == phrase


# --- get_tasks ---------------------------------------------------------------------------

EXPENSE = TaskDetails(
    handle="hcjj4",
    task=make_task(
        "Submit expense report",
        list_name="Work",
        due=day(-2),
        reminder=clock(2, 9),
        importance="high",
        recurrence=recurring(type="weekly", interval=1, daysOfWeek=["monday", "wednesday"]),
        categories=("Finance", "Urgent"),
        created=datetime(2026, 11, 20, 14, 3, tzinfo=SHANGHAI),
        modified=datetime(2026, 12, 1, 9, 12, tzinfo=SHANGHAI),
        has_attachments=True,
        note="Receipts are in the shared folder.\n\nAsk Dana for the cost centre.",
    ),
    steps=(Step("step-1", "Collect receipts", True), Step("step-2", "Fill in the form", False)),
    links=(Link("Expense portal", "https://example.com/expenses"),),
    attachments=(Attachment("receipt.pdf", "application/pdf", 122_880),),
)
BARE = (
    "k3m9p  Call dentist\nList: Tasks\nStatus: not started\n"
    "Created: 2026-11-01 09:00 · Modified: 2026-11-01 09:00"
)


def details_of(**fields) -> TaskDetails:
    return TaskDetails("k3m9p", make_task("Call dentist", **fields), (), (), ())


def test_task_block_shows_every_line_in_the_documented_order():
    assert render.task_block(EXPENSE, TODAY) == "\n".join(
        [
            "hcjj4  Submit expense report",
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
            "Receipts are in the shared folder.",
            "",
            "Ask Dana for the cost centre.",
        ]
    )


def test_task_block_omits_the_lines_that_have_no_value():
    assert render.task_block(details_of(), TODAY) == BARE


@pytest.mark.parametrize(
    ("fields", "line"),
    [
        ({"status": "inProgress"}, "Status: in progress"),
        ({"status": "waitingOnOthers"}, "Status: waiting on others"),
        ({"status": "deferred"}, "Status: deferred"),
        ({"status": "completed", "completed": day(-1)}, "Status: completed 2026-12-03"),
        ({"due": day(0)}, "Due: Fri 2026-12-04 (today)"),
        ({"due": day(1)}, "Due: Sat 2026-12-05 (tomorrow)"),
        ({"due": day(9)}, "Due: Sun 2026-12-13"),
        ({"due": day(-9), "status": "completed"}, "Due: Wed 2026-11-25"),  # done: not overdue
        ({"importance": "low"}, "Importance: low"),
        ({"reminder": clock(24, 18)}, "Reminder: 2026-12-24 18:00"),
        ({"categories": ("Health",)}, "Categories: Health"),
    ],
)
def test_task_block_line(fields, line):
    assert line in render.task_block(details_of(**fields), TODAY).splitlines()


def test_task_block_counts_checked_steps_and_numbers_them_from_one():
    steps = (Step("a", "Pack", True), Step("b", "Lock up", True), Step("c", "Leave", False))
    block = render.task_block(TaskDetails("k3m9p", make_task("Trip"), steps, (), ()), TODAY)
    assert block.endswith("\nSteps (2/3 done):\n  1. [x] Pack\n  2. [x] Lock up\n  3. [ ] Leave")


def test_task_block_shows_a_link_without_a_name_as_its_url():
    links = (Link("", "https://example.com/a"), Link("Wiki", "https://example.com/b"))
    block = render.task_block(TaskDetails("k3m9p", make_task("Read"), (), links, ()), TODAY)
    assert block.endswith("\nLinks:\n  - https://example.com/a\n  - Wiki: https://example.com/b")


def test_task_block_shows_a_link_that_is_named_by_its_own_url_once():
    """A link that create_tasks is given without a name is stored under its url."""
    links = (Link("https://example.com/a", "https://example.com/a"), Link("a", "https://a.example"))
    block = render.task_block(TaskDetails("k3m9p", make_task("Read"), (), links, ()), TODAY)
    assert block.endswith("\nLinks:\n  - https://example.com/a\n  - a: https://a.example")


@pytest.mark.parametrize(
    ("size", "shown"),
    [(0, "0 B"), (1023, "1023 B"), (1024, "1 KB"), (122_880, "120 KB"), (5_767_168, "5.5 MB")],
)
def test_attachment_sizes_are_rounded_to_a_readable_unit(size, shown):
    attachments = (Attachment("scan.png", "image/png", size),)
    block = render.task_block(TaskDetails("k3m9p", make_task("File"), (), (), attachments), TODAY)
    assert block.splitlines()[-2:] == ["Attachments:", f"  - scan.png (image/png, {shown})"]


def test_get_tasks_separates_blocks_and_failure_lines_with_a_line_of_dashes():
    gone = "q7wxz: This task no longer exists."  # a note may hold blank lines, so they mark nothing
    text = render.get_tasks([details_of(), gone, details_of()], TODAY)
    assert text == f"{BARE}\n\n---\n\n{gone}\n\n---\n\n{BARE}"


# --- html notes --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("html", "text"),
    [
        ("<p>Hello <b>world</b></p>", "Hello world"),
        ("one<br>two<br/>three", "one\ntwo\nthree"),
        ("<div>first</div><div>second</div>", "first\nsecond"),
        ("<div>above</div><div><br></div><div>below</div>", "above\n\nbelow"),
        ("<ul><li>milk</li><li>eggs</li></ul>", "milk\neggs"),
        ("<p>Fish &amp; chips &lt;3 caf&#233;&nbsp;!</p>", "Fish & chips <3 café !"),
        ("<p>spread\r\n   over\n\tlines</p>", "spread over lines"),
        ("plain words", "plain words"),
        (
            "<html><head><title>Mail</title><style>p{margin:0}</style></head>"
            "<body><!-- hidden --><p>Body</p><script>track()</script></body></html>",
            "Body",
        ),
        ("<html><body></body></html>", ""),
    ],
)
def test_html_becomes_text_with_line_breaks_at_block_ends(html, text):
    assert html_to_text(html) == text
