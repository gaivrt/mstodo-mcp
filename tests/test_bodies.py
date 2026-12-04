"""The request bodies of the writes, built from the items of a call without any server.

The due date and the repetition of a task are not in them: test_schedule.py has those.
"""

from zoneinfo import ZoneInfo

import pytest
from server_harness import SHANGHAI, TODAY, make_task, wall

from mstodo_mcp import bodies
from mstodo_mcp.items import NewTask, TaskUpdate

NEW_YORK = ZoneInfo("America/New_York")
TOO_LONG = (
    "The title is {} characters long, and To Do keeps only the first 255 (most emoji count "
    "as 2). Shorten it and put the rest in note."
)


def new(zone: ZoneInfo = SHANGHAI, **fields) -> dict:
    return bodies.new_task(NewTask(**({"title": "Task"} | fields)), zone, TODAY)


def patch(current=None, **fields) -> dict:
    return bodies.task_patch(TaskUpdate(task="hcjj4", **fields), SHANGHAI, TODAY, current)


def text(content: str) -> dict:
    return {"content": content, "contentType": "text"}


# --- a new task --------------------------------------------------------------------------


def test_a_new_task_holds_only_what_was_given():
    assert new() == {"title": "Task"}
    assert new(title="  Buy milk ") == {"title": "Buy milk"}
    assert new(note="", categories=[], steps=[], links=[]) == {"title": "Task"}
    assert new(due="none", reminder="None", repeat=" NONE ") == {"title": "Task"}


def test_a_new_task_carries_every_field_in_graph_terms():
    body = new(
        title="Pay rent",
        note="By bank transfer.\n\nBefore noon.",
        due="2026-12-10",  # not part of this body, and neither is repeat: schedule has the two
        reminder="2026-12-09 18:30",
        importance="high",
        categories=["Home", "Money"],
        repeat="monthly",
        links=[{"url": "https://bank.example"}, {"url": "https://x.example/c", "name": "Contract"}],
        steps=["Check the amount"],  # nor are the steps: each is a request of its own
    )
    assert body == {
        "title": "Pay rent",
        "body": text("By bank transfer.\n\nBefore noon."),
        "reminderDateTime": wall("2026-12-09T18:30:00"),
        "isReminderOn": True,
        "importance": "high",
        "categories": ["Home", "Money"],
        "linkedResources": [
            {
                "webUrl": "https://bank.example",
                "displayName": "https://bank.example",
                "applicationName": "mstodo-mcp",
            },
            {
                "webUrl": "https://x.example/c",
                "displayName": "Contract",
                "applicationName": "mstodo-mcp",
            },
        ],
    }


@pytest.mark.parametrize(
    ("zone", "name"), [(SHANGHAI, "China Standard Time"), (NEW_YORK, "Eastern Standard Time")]
)
def test_a_reminder_is_written_as_wall_time_in_the_users_zone(zone, name):
    body = new(zone, reminder="+3d 07:45")
    assert body["reminderDateTime"] == wall("2026-12-07T07:45:00", name)
    # A reminder that names its own offset is the same instant, on the user's clock.
    there = {"Asia/Shanghai": "2026-12-08T20:00:00", "America/New_York": "2026-12-08T07:00:00"}
    assert new(zone, reminder="2026-12-08T12:00:00Z")["reminderDateTime"] == wall(
        there[zone.key], name
    )


@pytest.mark.parametrize(
    ("fields", "why"),
    [
        ({"title": " \t"}, "The title is blank."),
        ({"reminder": "tomorrow"}, "Invalid date and time 'tomorrow'. Use 'YYYY-MM-DD HH:MM', "),
    ],
)
def test_a_new_task_that_cannot_work_says_why(fields, why):
    with pytest.raises(ValueError) as refused:
        new(**fields)
    assert str(refused.value).startswith(why)


def test_a_title_may_be_as_long_as_to_do_keeps():
    assert new(title="x" * 255) == {"title": "x" * 255}
    assert new(title="x" * 253 + "🛒") == {"title": "x" * 253 + "🛒"}  # the emoji counts as two
    assert patch(title=f"  {'x' * 255}\n") == {"title": "x" * 255}  # measured as it is sent


@pytest.mark.parametrize(
    ("title", "length"), [("x" * 256, 256), ("y" * 300, 300), ("x" * 254 + "🛒", 256)]
)
def test_a_title_longer_than_to_do_keeps_is_refused(title, length):
    """Graph would cut it to 255 without a word; it is taken to count in UTF-16 units."""
    for build in (lambda: new(title=title), lambda: patch(title=title)):
        with pytest.raises(ValueError) as refused:
            build()
        assert str(refused.value) == TOO_LONG.format(length)


def test_steps_are_bodies_of_their_own_in_the_order_given():
    item = NewTask(title="Trip", steps=["Pack", " Lock up ", "Leave"])
    assert bodies.new_steps(item) == [
        {"displayName": "Pack"},
        {"displayName": "Lock up"},
        {"displayName": "Leave"},
    ]
    assert bodies.new_steps(NewTask(title="Trip")) == []
    with pytest.raises(ValueError, match="Step 2 is blank."):
        bodies.new_steps(NewTask(title="Trip", steps=["Pack", "  "]))


# --- a change to a task ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "properties"),
    [
        ({"title": " Call the dentist "}, {"title": "Call the dentist"}),
        ({"note": "Ask for Dr. Wu."}, {"body": text("Ask for Dr. Wu.")}),
        ({"note": ""}, {"body": text("")}),
        (
            {"reminder": "tomorrow 09:00"},
            {"reminderDateTime": wall("2026-12-05T09:00:00"), "isReminderOn": True},
        ),
        ({"reminder": "none"}, {"isReminderOn": False, "reminderDateTime": None}),
        ({"importance": "low"}, {"importance": "low"}),
        ({"categories": ["Health"]}, {"categories": ["Health"]}),
        ({"categories": []}, {"categories": []}),
        ({"status": "not started"}, {"status": "notStarted"}),
        ({"status": "in progress"}, {"status": "inProgress"}),
        ({"status": "waiting on others"}, {"status": "waitingOnOthers"}),
        ({"status": "deferred"}, {"status": "deferred"}),
        ({"status": "completed"}, {"status": "completed"}),
        (
            {"title": "Dentist", "importance": "high", "status": "deferred"},
            {"title": "Dentist", "importance": "high", "status": "deferred"},
        ),
        # The due date and the repetition are not in the patch: schedule has the two.
        ({"title": "Dentist", "due": "+3d", "repeat": "weekly"}, {"title": "Dentist"}),
        ({"due": "none"}, {}),
        ({"repeat": "daily"}, {}),
    ],
)
def test_a_patch_holds_the_changed_properties_and_no_others(fields, properties):
    assert patch(**fields) == properties


def test_append_note_adds_a_line_to_the_note_the_task_has():
    assert patch(make_task(note="Line one.\n\nLine two."), append_note="Line three.") == {
        "body": text("Line one.\n\nLine two.\nLine three.")
    }
    assert patch(make_task(note=""), append_note="First line.") == {"body": text("First line.")}


@pytest.mark.parametrize(
    ("fields", "why"),
    [
        ({}, "Nothing to change: give at least one field besides task."),
        ({"note": "a", "append_note": "b"}, "note replaces the note and append_note adds to it"),
        ({"title": "  "}, "The title is blank."),
        ({"reminder": "09:00"}, "Invalid date and time '09:00'."),
    ],
)
def test_a_change_that_cannot_work_says_why(fields, why):
    with pytest.raises(ValueError) as refused:
        patch(**fields)
    assert str(refused.value).startswith(why)


@pytest.mark.parametrize(
    ("fields", "reads"),
    [
        ({"note": "new"}, True),  # to show what the new note replaces
        ({"note": ""}, True),
        ({"append_note": "more"}, True),
        # How a due date or a repetition is sent depends on the ones that the task has.
        ({"due": "today"}, True),
        ({"due": "none"}, True),
        ({"repeat": "weekly"}, True),
        ({"repeat": "none"}, True),
        ({"title": "T", "due": "today", "repeat": "weekly", "status": "completed"}, True),
        ({"title": "T", "reminder": "none", "status": "completed"}, False),
        ({"importance": "high", "categories": []}, False),
    ],
)
def test_a_task_is_read_first_only_where_the_change_depends_on_it(fields, reads):
    assert bodies.reads_task(TaskUpdate(task="hcjj4", **fields)) is reads


def test_a_list_is_named_by_its_display_name():
    assert bodies.list_name("Errands") == {"displayName": "Errands"}
