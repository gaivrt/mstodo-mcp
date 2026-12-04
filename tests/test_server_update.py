"""update_tasks through the real server: what each field changes, clears and answers.

How a due date and a repetition are sent is in test_server_update_repeat.py.
"""

import copy

import pytest
from fake_graph import FakeGraph
from server_harness import EXPENSE_NOTE, NOW, ok, seed, serve

pytestmark = pytest.mark.anyio

EXPENSE_LINE = (
    "Submit expense report  (due Wed 2026-12-02, overdue 2d; high; repeats; "
    "reminder 2026-12-02 09:00; note; attachments; #Finance; #Urgent)  [Work]"
)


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


def utc(text: str) -> dict:
    return {"dateTime": f"{text}.0000000", "timeZone": "UTC"}


def text_body(content: str) -> dict:
    return {"content": content, "contentType": "text"}


# --- changing ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "change", "shown", "written"),
    [
        (
            "dentist",
            {"title": " Ring the dentist "},
            "Ring the dentist  (due Fri 2026-12-04, today; reminder 2026-12-04 15:00)  [Tasks]",
            {"title": "Ring the dentist"},
        ),
        (
            "passport",
            {"due": "+3d"},
            "Renew passport  (due Mon 2026-12-07; low)  [Tasks]",
            {"dueDateTime": utc("2026-12-06T16:00:00")},
        ),
        (
            "passport",
            {"reminder": "tomorrow 08:15"},
            "Renew passport  (low; reminder 2026-12-05 08:15)  [Tasks]",
            {"reminderDateTime": utc("2026-12-05T00:15:00"), "isReminderOn": True},
        ),
        (
            "dentist",
            {"importance": "high"},
            "Call dentist  (due Fri 2026-12-04, today; high; reminder 2026-12-04 15:00)  [Tasks]",
            {"importance": "high"},
        ),
        (
            "passport",
            {"categories": ["Travel", "Papers"]},
            "Renew passport  (low; #Travel; #Papers)  [Tasks]",
            {"categories": ["Travel", "Papers"]},
        ),
        (
            "passport",
            {"status": "waiting on others"},
            "Renew passport  (low; waiting on others)  [Tasks]",
            {"status": "waitingOnOthers"},
        ),
        (
            "slides",
            {"status": "not started"},
            "Prepare Q4 slides  (due Fri 2026-12-11; #Finance)  [Work]",
            {"status": "notStarted"},
        ),
        (
            "passport",
            {"status": "completed"},
            "Renew passport  (completed 2026-12-04; low)  [Tasks]",
            {"status": "completed"},
        ),
    ],
)
async def test_a_field_given_alone_changes_alone(
    fake, ids, server, handles, name, change, shown, written
):
    task = fake.task(getattr(ids, name))  # the fake changes this very dict
    before, handle = copy.deepcopy(task), handles[task["title"]]
    text = await ok(server, "update_tasks", updates=[{"task": handle, **change}])
    assert text.split("\n") == ["Updated 1 task.", "", f"{handle}  {shown}"]
    assert {key: task[key] for key in written} == written
    kept = before.keys() - written.keys() - {"lastModifiedDateTime"}
    assert {key: task[key] for key in kept} == {key: before[key] for key in kept}


async def test_several_fields_of_several_tasks_change_in_one_call(fake, ids, server, handles):
    dentist, milk, passport = (
        handles[title] for title in ("Call dentist", "Buy oat milk", "Renew passport")
    )
    text = await ok(
        server,
        "update_tasks",
        updates=[
            {"task": dentist, "title": "Call Dr. Wu", "due": "tomorrow", "categories": ["Health"]},
            {"task": milk.upper(), "status": "in progress", "reminder": "2026-12-05 10:00"},
            {"task": passport, "due": "2027-01-15", "importance": "normal"},
        ],
    )
    assert text.split("\n") == [
        "Updated 3 tasks.",
        "",
        f"{dentist}  Call Dr. Wu  (due Sat 2026-12-05, tomorrow; reminder 2026-12-04 15:00; "
        "#Health)  [Tasks]",
        f"{milk}  Buy oat milk  (due Sat 2026-12-05, tomorrow; in progress; "
        "reminder 2026-12-05 10:00)  [🛒 Groceries]",
        f"{passport}  Renew passport  (due Fri 2027-01-15)  [Tasks]",
    ]
    # What the answer shows is what find_tasks shows from now on, under the same handles.
    listing = await ok(server, "find_tasks")
    assert all(line in listing.split("\n") for line in text.split("\n")[2:])


# --- clearing ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "change", "shown", "gone"),
    [
        ("dentist", {"due": "none"}, "(reminder 2026-12-04 15:00)", ["dueDateTime"]),
        ("dentist", {"reminder": "None"}, "(due Fri 2026-12-04, today)", ["reminderDateTime"]),
        ("veg", {"repeat": "NONE"}, "(due Fri 2026-12-04, today)", ["recurrence"]),
        ("veg", {"due": "none", "repeat": "none"}, "", ["dueDateTime", "recurrence"]),
    ],
)
async def test_none_takes_a_value_away(fake, ids, server, handles, name, change, shown, gone):
    task = fake.task(getattr(ids, name))
    handle, title = handles[task["title"]], task["title"]
    line = (await ok(server, "update_tasks", updates=[{"task": handle, **change}])).split("\n")[2]
    assert line.split("  ")[:-1] == [handle, title, *([shown] if shown else [])]
    assert not any(key in task for key in gone)
    assert task["isReminderOn"] is ("reminderDateTime" in task)  # off together with its time


async def test_everything_that_can_be_cleared_is_cleared_in_one_item(fake, ids, server, handles):
    expense = handles["Submit expense report"]
    cleared = {"due": "none", "repeat": "none", "reminder": "none", "note": "", "categories": []}
    text = await ok(server, "update_tasks", updates=[{"task": expense, **cleared}])
    assert text.split("\n") == [
        "Updated 1 task.",
        "",
        f"{expense}  Submit expense report  (high; attachments)  [Work]",
        "",
        f"Previous note of {expense}:",
        *EXPENSE_NOTE.split("\n"),
    ]
    task = fake.task(ids.expense)
    assert (task["body"], task["categories"], task["isReminderOn"]) == (text_body(""), [], False)
    assert not task.keys() & {"dueDateTime", "recurrence", "reminderDateTime"}


# --- notes -------------------------------------------------------------------------------


async def test_a_new_note_replaces_the_old_one_which_the_answer_then_shows(
    fake, ids, server, handles
):
    expense, dentist, contract = (
        handles[title]
        for title in ("Submit expense report", "Call dentist", "Re: contract renewal")
    )
    text = await ok(
        server,
        "update_tasks",
        updates=[
            {"task": expense, "note": "Sent on Friday.\n\nWaiting for Dana."},
            {"task": dentist, "note": "Ask about the crown."},  # had no note: nothing is lost
            {"task": contract, "note": "Signed."},  # an html note, shown as get_tasks reads it
        ],
    )
    assert text.split("\n") == [
        "Updated 3 tasks.",
        "",
        f"{expense}  {EXPENSE_LINE}",
        f"{dentist}  Call dentist  (due Fri 2026-12-04, today; reminder 2026-12-04 15:00; note)"
        "  [Tasks]",
        f"{contract}  Re: contract renewal  (note)  [Flagged Emails]",
        "",
        f"Previous note of {expense}:",
        "Receipts are in the shared folder.",
        "Ask Dana for the cost centre.",
        "",
        f"Previous note of {contract}:",
        "Please sign & return by Friday.",
    ]
    assert fake.task(ids.expense)["body"] == text_body("Sent on Friday.\n\nWaiting for Dana.")
    assert fake.task(ids.contract)["body"] == text_body("Signed.")


async def test_a_note_that_stays_the_same_is_not_shown_as_replaced(server, handles):
    expense = handles["Submit expense report"]
    text = await ok(server, "update_tasks", updates=[{"task": expense, "note": EXPENSE_NOTE}])
    assert text.split("\n") == ["Updated 1 task.", "", f"{expense}  {EXPENSE_LINE}"]


async def test_append_note_adds_a_line_to_a_note_an_empty_note_and_an_html_note(
    fake, ids, server, handles
):
    titles = ("Submit expense report", "Call dentist", "Re: contract renewal")
    updates = [{"task": handles[title], "append_note": "Signed on Monday."} for title in titles]
    text = await ok(server, "update_tasks", updates=updates)
    assert text.split("\n")[0] == "Updated 3 tasks." and "Previous note" not in text
    assert fake.task(ids.expense)["body"] == text_body(f"{EXPENSE_NOTE}\nSigned on Monday.")
    assert fake.task(ids.dentist)["body"] == text_body("Signed on Monday.")
    assert fake.task(ids.contract)["body"] == text_body(
        "Please sign & return by Friday.\nSigned on Monday."
    )


# --- repetition --------------------------------------------------------------------------


async def test_completing_a_repeating_task_through_status_says_when_it_is_due_next(
    fake, ids, server, handles
):
    veg = handles["Order veg box"]
    text = await ok(server, "update_tasks", updates=[{"task": veg, "status": "completed"}])
    assert text.split("\n")[2] == (
        f"{veg}  Order veg box  (due Fri 2026-12-11; repeats)  [🛒 Groceries]"
        "  + completed this occurrence; next due Fri 2026-12-11"
    )
