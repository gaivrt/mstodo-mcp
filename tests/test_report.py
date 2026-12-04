"""The answers of the write tools, put together without any server."""

import httpx
import pytest
from server_harness import TO_CHECK, TODAY, make_task

from mstodo_mcp import report
from mstodo_mcp.graph import GraphError
from mstodo_mcp.report import Done, ToCheck

BROKEN = httpx.ConnectError("All connection attempts failed")
UNREACHABLE = "No valid answer from Microsoft Graph (ConnectError: All connection attempts failed)."
REFUSED = GraphError(400, "BadRequest", "No.")


def test_an_answer_is_a_summary_then_a_line_per_item_in_the_order_given():
    outcomes = [
        Done("hcjj4", make_task("Call dentist", due=TODAY)),
        "zzzzz: Unknown task 'zzzzz'. Run find_tasks to look it up first.",
        Done("k2m9p", make_task("Pay rent", list_name="Work"), remark="3 steps, 1 link"),
    ]
    assert report.answer("updated", outcomes, TODAY).split("\n") == [
        "Updated 2 of 3 tasks.",
        "",
        "hcjj4  Call dentist  (due Fri 2026-12-04, today)  [Tasks]",
        "zzzzz: Unknown task 'zzzzz'. Run find_tasks to look it up first.",
        "k2m9p  Pay rent  [Work]  + 3 steps, 1 link",
    ]


@pytest.mark.parametrize(
    ("verb", "done", "failed", "summary"),
    [
        ("created", 3, 0, "Created 3 tasks."),
        ("created", 1, 0, "Created 1 task."),
        ("created", 2, 1, "Created 2 of 3 tasks."),
        ("updated", 1, 1, "Updated 1 of 2 tasks."),
        ("completed", 0, 2, "No task was completed."),
        ("reopened", 2, 0, "Reopened 2 tasks."),
        ("reopened", 0, 1, "No task was reopened."),
    ],
)
def test_the_summary_says_how_many_of_the_items_worked(verb, done, failed, summary):
    outcomes = [Done("hcjj4", make_task())] * done + ["k2m9p: It did not work."] * failed
    assert report.answer(verb, outcomes, TODAY).split("\n")[:2] == [summary, ""]


def test_an_item_to_check_is_counted_apart_from_those_done_and_those_not_done():
    """Its request may have arrived, so the summary must not read as "try again"."""
    outcomes = [
        Done("hcjj4", make_task("Call dentist", due=TODAY)),
        "zzzzz: Unknown task 'zzzzz'. Run find_tasks to look it up first.",
        ToCheck(f"k2m9p: {UNREACHABLE} {report.UNSURE}"),
    ]
    assert report.answer("updated", outcomes, TODAY).split("\n") == [
        f"3 tasks: 1 updated, 1 not updated, 1 to check. {TO_CHECK}",
        "",
        "hcjj4  Call dentist  (due Fri 2026-12-04, today)  [Tasks]",
        "zzzzz: Unknown task 'zzzzz'. Run find_tasks to look it up first.",
        f"k2m9p: {UNREACHABLE} The task may or may not have been changed: check with get_tasks "
        "before trying again.",
    ]


@pytest.mark.parametrize(
    ("verb", "done", "failed", "unsure", "counted"),
    [
        ("created", 0, 0, 1, "1 task: 1 to check."),
        ("created", 1, 0, 1, "2 tasks: 1 created, 1 to check."),
        ("created", 0, 2, 1, "3 tasks: 2 not created, 1 to check."),
        ("completed", 2, 1, 3, "6 tasks: 2 completed, 1 not completed, 3 to check."),
        ("reopened", 0, 0, 2, "2 tasks: 2 to check."),
        ("deleted", 0, 1, 1, "2 tasks: 1 not deleted, 1 to check."),
    ],
)
def test_while_an_item_is_to_check_the_summary_counts_the_three_kinds(
    verb, done, failed, unsure, counted
):
    """It never says that nothing was done, and never counts the done ones alone."""
    outcomes = [Done("hcjj4", make_task())] * done + ["k2m9p: It did not work."] * failed
    outcomes += [ToCheck("q7r8s: Who knows.")] * unsure
    assert report.answer(verb, outcomes, TODAY).split("\n")[:2] == [f"{counted} {TO_CHECK}", ""]


def test_replaced_notes_follow_the_lines_each_under_its_handle():
    outcomes = [
        Done("hcjj4", make_task("A", note="New."), old_note="Line one.\n\nLine two."),
        Done("k2m9p", make_task("B")),
        Done("q7r8s", make_task("C"), old_note="Gone now."),
    ]
    assert report.answer("updated", outcomes, TODAY).split("\n")[2:] == [
        "hcjj4  A  (note)  [Tasks]",
        "k2m9p  B  [Tasks]",
        "q7r8s  C  [Tasks]",
        "",
        "Previous note of hcjj4:",
        "Line one.",
        "",
        "Line two.",
        "",
        "Previous note of q7r8s:",
        "Gone now.",
    ]


@pytest.mark.parametrize(
    ("added", "steps", "links", "error", "remark"),
    [
        (0, 0, 0, None, ""),
        (3, 3, 1, None, "3 steps, 1 link"),
        (1, 1, 0, None, "1 step"),
        (0, 0, 2, None, "2 links"),
        (2, 3, 0, REFUSED, f"2 of 3 steps (step 3 failed: {REFUSED})"),
        (0, 1, 1, REFUSED, f"0 of 1 step (step 1 failed: {REFUSED}), 1 link"),
        (1, 3, 0, BROKEN, f"1 of 3 steps (step 2 may or may not have been added: {UNREACHABLE})"),
    ],
)
def test_the_remark_on_a_new_task_counts_its_steps_and_links(added, steps, links, error, remark):
    assert report.extras(added, steps, links, error) == remark


def test_a_task_that_was_to_be_created_is_named_by_its_position_and_title():
    name = report.new_name(2, "  Buy milk ")
    assert name == '#2 "Buy milk"'
    assert report.not_created(name, REFUSED) == f'#2 "Buy milk" was not created: {REFUSED}'
    unsure = report.maybe_created(name, BROKEN)
    assert unsure == (
        f'#2 "Buy milk" may or may not have been created: {UNREACHABLE} '
        "Check with find_tasks before creating it again."
    )
    assert isinstance(unsure, ToCheck)  # neither created nor known not to be
    assert report.not_attempted(name) == '#2 "Buy milk" was not attempted.'


def test_a_long_title_is_shortened_where_it_only_tells_the_items_apart():
    long = ("Quarterly report " * 18).strip()
    start = "Quarterly report Quarterly report Quarterly report Quarterly"
    assert report.new_name(1, long) == f'#1 "{start}…"'
    assert report.new_name(2, "T" * 60) == f'#2 "{"T" * 60}"'
    assert report.new_name(3, "T" * 59 + " and more") == f'#3 "{"T" * 59}…"'


@pytest.mark.parametrize(
    ("done", "failed", "lines"),
    [
        (2, 0, ["Deleted 2 tasks. Their handles no longer work.", ""]),
        (1, 1, ["Deleted 1 of 2 tasks. Their handles no longer work.", ""]),
        (0, 2, ["No task was deleted.", ""]),
    ],
)
def test_a_note_follows_the_summary_only_when_an_item_worked(done, failed, lines):
    outcomes = [Done("hcjj4", make_task())] * done + ["k2m9p: It did not work."] * failed
    text = report.answer("deleted", outcomes, TODAY, "Their handles no longer work.")
    assert text.split("\n")[:2] == lines


def test_the_note_follows_what_the_summary_says_of_the_items_to_check():
    lost, note = ToCheck("q7r8s: Who knows."), "Their handles no longer work."
    text = report.answer("deleted", [Done("hcjj4", make_task()), lost], TODAY, note)
    assert text.split("\n")[0] == f"2 tasks: 1 deleted, 1 to check. {TO_CHECK} {note}"
    text = report.answer("deleted", [lost, "k2m9p: It did not work."], TODAY, note)
    assert text.split("\n")[0] == f"2 tasks: 1 not deleted, 1 to check. {TO_CHECK}"


def test_a_list_write_is_answered_in_one_sentence():
    assert report.list_created("Errands") == 'Created list "Errands".'
    assert report.list_renamed("Errands", "Shopping") == 'Renamed list "Errands" to "Shopping".'


def test_an_unreachable_graph_is_described_by_the_kind_of_failure():
    assert report.unreachable(BROKEN) == UNREACHABLE
    silent = report.unreachable(httpx.ReadTimeout(""))
    assert silent == "No valid answer from Microsoft Graph (ReadTimeout)."
