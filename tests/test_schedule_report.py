"""What the write tools say about the due date and the repetition of a task, without a server."""

from datetime import date

import httpx
from fake_helpers import kept
from server_harness import SHANGHAI, TODAY, make_task

from mstodo_mcp import schedule, schedule_report
from mstodo_mcp.auth import NOT_SIGNED_IN, NotSignedIn
from mstodo_mcp.graph import GraphError
from mstodo_mcp.items import TaskUpdate
from mstodo_mcp.report import UNSURE

BROKEN = httpx.ConnectError("All connection attempts failed")
UNREACHABLE = "No valid answer from Microsoft Graph (ConnectError: All connection attempts failed)."
REFUSED = GraphError(503, "serviceUnavailable", "Try again later")
FRIDAYS = kept("weekly", "2026-12-04", daysOfWeek=["friday"])
VEG = make_task("Order veg box", due=TODAY, recurrence=FRIDAYS)
DENTIST = make_task("Call dentist", due=TODAY)
REMOVED = (
    "The due date and the repetition this task had ({}) were removed to make way for the new "
    "ones, and the request that writes those, with the rest of this item,"
)


def wanted(old, **fields) -> schedule.Wanted:
    return schedule.change(TaskUpdate(task="hcjj4", **fields), SHANGHAI, TODAY, old)


def test_a_task_that_comes_back_as_it_was_wanted_gets_only_the_other_remarks():
    daily = wanted(DENTIST, repeat="daily")
    back = make_task(due=TODAY, recurrence=kept("daily", "2026-12-04"))
    assert schedule_report.remark(daily, back) == ""
    assert schedule_report.remark(daily, back, "", "2 steps", "") == "2 steps"
    assert schedule_report.remark(None, VEG, "completed this occurrence") == (
        "completed this occurrence"
    )


def test_a_due_date_moved_to_the_first_day_of_the_rule_is_said():
    mondays = wanted(DENTIST, repeat="weekly on mon")
    back = make_task(due=date(2026, 12, 7), recurrence=kept("weekly", "2026-12-07"))
    assert schedule_report.remark(mondays, back, "1 link") == (
        "due moved to Mon 2026-12-07, the first day of the rule; 1 link"
    )


def test_a_task_that_graph_returns_otherwise_than_it_was_sent_is_said_to_be_so():
    """The net under the shapes that are sent: with them it should never show."""
    daily = wanted(DENTIST, repeat="daily")
    late = make_task(due=date(2026, 12, 5), recurrence=kept("daily", "2026-12-05"))
    assert schedule_report.remark(daily, late) == (
        "Graph returned (due Sat 2026-12-05, repeating every day) where (due Fri 2026-12-04, "
        "repeating every day) was sent: check the task with get_tasks"
    )
    assert schedule_report.remark(daily, DENTIST, "2 steps") == (
        "Graph returned (due Fri 2026-12-04, not repeating) where (due Fri 2026-12-04, "
        "repeating every day) was sent: check the task with get_tasks; 2 steps"
    )
    ended = wanted(VEG, repeat="none")  # the due date stays
    assert schedule_report.remark(ended, make_task()) == (
        "Graph returned (no due date, not repeating) where (due Fri 2026-12-04, not repeating) "
        "was sent: check the task with get_tasks"
    )
    cleared = wanted(VEG, due="none", repeat="none")
    assert schedule_report.remark(cleared, VEG) == (
        "Graph returned (due Fri 2026-12-04, repeating every week on Fri) where (no due date, "
        "not repeating) was sent: check the task with get_tasks"
    )
    assert schedule_report.remark(cleared, make_task()) == ""


def test_a_task_that_already_is_as_asked_is_not_compared_with_anything_sent():
    same = wanted(VEG, repeat="weekly")
    assert same.fields == {}
    assert schedule_report.remark(same, VEG, schedule_report.SAME) == (
        "nothing was sent: the due date and the repetition are as asked already"
    )


def test_a_task_that_comes_back_open_from_being_completed_is_a_repeating_one():
    again = make_task(due=date(2026, 12, 11), recurrence=FRIDAYS)
    assert schedule_report.next_occurrence(again) == (
        "completed this occurrence; next due Fri 2026-12-11"
    )
    assert schedule_report.next_occurrence(make_task(recurrence=FRIDAYS)) == (
        "completed this occurrence"
    )
    assert schedule_report.next_occurrence(make_task(status="completed", completed=TODAY)) == ""


def test_a_clear_that_graph_answers_with_what_was_to_go_stops_the_item():
    for left, shown in (
        (VEG, "due Fri 2026-12-04, repeating every week on Fri"),
        (DENTIST, "due Fri 2026-12-04, not repeating"),
        (make_task(recurrence=kept("daily", "2026-12-04")), "no due date, repeating every day"),
    ):
        assert schedule_report.not_cleared(left) == (
            "Graph was asked to remove the due date and the repetition of this task, to make way "
            f"for the new ones, and answered with a task that still shows: {shown}. Nothing more "
            "was sent, so nothing else of this item was applied: check the task with get_tasks."
        )


def test_a_failure_after_the_clear_says_what_is_gone_and_what_finishes_the_change():
    moved = wanted(VEG, due="2026-12-09")  # keeps its rule, now on Wednesdays
    removed = REMOVED.format("due Fri 2026-12-04, repeating every week on Fri")
    again = 'due: "2026-12-09" and repeat: "every week"'
    assert schedule_report.cut_short(REFUSED, VEG, moved, cleared=True) == (
        f"{removed} failed, so none of that was applied. To finish the change, send this item "
        f"again with {again}. The failure: Graph API error 503 (serviceUnavailable): Try again "
        "later"
    )
    assert schedule_report.cut_short(NotSignedIn(NOT_SIGNED_IN), VEG, moved, cleared=True) == (
        f"{removed} failed, so none of that was applied. To finish the change, send this item "
        f"again with {again}. The failure: {NOT_SIGNED_IN}"
    )
    assert schedule_report.cut_short(BROKEN, VEG, moved, cleared=True) == (
        f"{removed} may or may not have been written: check with get_tasks. {UNREACHABLE} If it "
        f"was not written, send this item again with {again}."
    )


def test_the_values_that_finish_a_change_are_in_the_form_that_the_item_takes():
    for old, fields, again in (
        (VEG, {"repeat": "every 2 weeks on thu, mon"}, ("2026-12-07", "every 2 weeks on mon, thu")),
        (DENTIST, {"due": "+6d", "repeat": "monthly"}, ("2026-12-10", "every month")),
        (VEG, {"due": "2027-01-15", "repeat": "every 3 years"}, ("2027-01-15", "every 3 years")),
        (VEG, {"due": "tomorrow", "repeat": "none"}, ("2026-12-05", "none")),
    ):
        line = schedule_report.cut_short(REFUSED, old, wanted(old, **fields), cleared=True)
        assert 'send this item again with due: "{}" and repeat: "{}". '.format(*again) in line
    plain = schedule_report.cut_short(
        REFUSED, DENTIST, wanted(DENTIST, due="+6d", repeat="daily"), True
    )
    assert plain.startswith(REMOVED.format("due Fri 2026-12-04, not repeating"))


def test_a_clear_that_fails_is_a_failure_of_the_item_like_any_other():
    """Refused by Graph, nothing changed. Unanswered, it may have taken away what the task had."""
    moved = wanted(VEG, due="2026-12-09")
    assert schedule_report.cut_short(REFUSED, VEG, moved, cleared=False) == str(REFUSED)
    lost = NotSignedIn(NOT_SIGNED_IN)
    assert schedule_report.cut_short(lost, VEG, moved, cleared=False) == NOT_SIGNED_IN
    assert schedule_report.cut_short(BROKEN, VEG, moved, cleared=False) == (
        f"{UNREACHABLE} {UNSURE} It was the request that removes the due date and the repetition "
        "this task has (due Fri 2026-12-04, repeating every week on Fri) to make way for the new "
        "ones, and nothing else of this item was sent: when trying again, give due: "
        '"2026-12-09" and repeat: "every week", which is right whether they were removed or not.'
    )
