"""Tasks in the fake Graph service: creating, validating, updating and deleting them."""

from datetime import timedelta

import pytest
from fake_graph import Fault
from fake_helpers import (
    CST,
    GHOST,
    NOW,
    STAMP,
    api_fixture,  # noqa: F401
    at,
    error_of,
    fake_fixture,  # noqa: F401
    kept,
    recurring,
    utc,
)

pytestmark = pytest.mark.anyio


async def test_created_task_has_defaults_and_omits_unset_fields(fake, api):
    list_id = fake.add_list("Tasks")
    created = await api.post(f"/me/todo/lists/{list_id}/tasks", json={"title": "Buy milk"})
    assert created.status_code == 201
    task = created.json()
    assert task == {
        "id": task["id"],
        "title": "Buy milk",
        "body": {"content": "", "contentType": "text"},
        "importance": "normal",
        "status": "notStarted",
        "categories": [],
        "isReminderOn": False,
        "hasAttachments": False,
        "createdDateTime": STAMP,
        "lastModifiedDateTime": STAMP,
    }
    assert (await api.get(f"/me/todo/lists/{list_id}/tasks/{task['id']}")).json() == task
    assert (await api.get(f"/me/todo/lists/{list_id}/tasks")).json() == {"value": [task]}
    stored = fake.task(task["id"])
    assert stored == {**task, "checklistItems": [], "linkedResources": [], "attachments": []}
    assert fake.tasks_in(list_id) == [stored]


async def test_written_task_fields_round_trip(fake, api):
    list_id = fake.add_list("Tasks")
    payload = {
        "title": "Plan the quarter",
        "body": {"content": "agenda\nof two lines", "contentType": "text"},
        "importance": "high",
        "status": "waitingOnOthers",
        "categories": ["Work", "Q4"],
        "isReminderOn": True,
        "reminderDateTime": at("2026-12-05T09:00:00", CST),
        "recurrence": recurring("weekly", "2026-12-05", "UTC", interval=2, daysOfWeek=["saturday"]),
        "dueDateTime": at("2026-12-05T00:00:00"),
    }
    task = (await api.post(f"/me/todo/lists/{list_id}/tasks", json=payload)).json()
    payload["reminderDateTime"] = utc("2026-12-05T01:00:00.0000000")
    payload["dueDateTime"] = utc("2026-12-05T00:00:00.0000000")
    payload["recurrence"] = kept("weekly", "2026-12-05", interval=2, daysOfWeek=["saturday"])
    assert {name: task[name] for name in payload} == payload


async def test_an_html_body_is_stored_as_the_text_real_graph_made_of_it(fake, api):
    """Seen once on real Graph: the words stay, what formatted them goes, and the kind is text."""
    list_id = fake.add_list("Tasks")
    html = "<p>para <b>bold</b></p><ul><li>item</li></ul>"
    body = {"title": "Minutes", "body": {"content": html, "contentType": "html"}}
    created = await api.post(f"/me/todo/lists/{list_id}/tasks", json=body)
    assert created.status_code == 201
    stored = {"content": "para bold\r\n\r\n  *   item\r\n", "contentType": "text"}
    assert created.json()["body"] == fake.task(created.json()["id"])["body"] == stored


async def test_what_graph_makes_of_any_other_html_body_is_not_guessed_at(fake, api):
    list_id = fake.add_list("Tasks")
    body = {"title": "Minutes", "body": {"content": "<b>agenda</b>", "contentType": "html"}}
    response = await api.post(f"/me/todo/lists/{list_id}/tasks", json=body)
    assert error_of(response) == (501, "NotImplemented")
    assert fake.tasks_in(list_id) == []


async def test_what_graph_makes_of_a_completed_task_created_with_a_rule_is_not_guessed_at(
    fake, api
):
    """Real Graph was never sent one; completing a task that repeats it answers in its own way."""
    list_id = fake.add_list("Tasks")
    body = {
        "title": "Water the plants",
        "status": "completed",
        "dueDateTime": at("2026-12-05T00:00:00"),
        "recurrence": recurring("daily", "2026-12-05", "UTC"),
    }
    response = await api.post(f"/me/todo/lists/{list_id}/tasks", json=body)
    assert error_of(response) == (501, "NotImplemented")
    assert fake.tasks_in(list_id) == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"title": ""},
        {"title": "   "},
        {"title": None},
        {"body": {"content": "no title"}},
        {"title": "x", "importance": "urgent"},
        {"title": "x", "importance": None},
        {"title": "x", "status": "done"},
        {"title": "x", "categories": "Work"},
        {"title": "x", "categories": [1]},
        {"title": "x", "isReminderOn": "yes"},
        {"title": "x", "body": "plain text"},
        {"title": "x", "body": {"content": "x", "contentType": "markdown"}},
        {"title": "x", "dueDate": "2026-12-05"},  # no such property
        {"title": "x", "id": "custom"},  # read-only
        {"title": "x", "completedDateTime": at("2026-12-01T00:00:00")},  # not completed
        {"title": "x", "status": "completed", "completedDateTime": None},  # not clearable
        {"title": "x", "recurrence": {"range": {"type": "noEnd", "startDate": "2026-12-05"}}},
        {
            "title": "x",
            "recurrence": recurring("fortnightly", "2026-12-05"),
            "dueDateTime": at("2026-12-05T00:00:00"),
        },
        {
            "title": "x",
            "recurrence": recurring("daily", "2026-12-05", interval=0),
            "dueDateTime": at("2026-12-05T00:00:00"),
        },
        {"title": "x", "linkedResources": {"webUrl": "https://example.com"}},
        {"title": "x", "linkedResources": [{"url": "https://example.com"}]},
        {"title": "x", "checklistItems": {"displayName": "one"}},
        {"title": "x", "checklistItems": [{"name": "one"}]},
        ["title"],
    ],
)
async def test_invalid_task_bodies_are_rejected(fake, api, body):
    list_id = fake.add_list("Tasks")
    response = await api.post(f"/me/todo/lists/{list_id}/tasks", json=body)
    assert error_of(response) == (400, "BadRequest")
    assert fake.tasks_in(list_id) == []


async def test_links_and_steps_can_be_created_with_the_task(fake, api):
    """Real Graph took both in the POST of a task (201); the task had them afterwards."""
    list_id = fake.add_list("Tasks")
    tasks_url = f"/me/todo/lists/{list_id}/tasks"
    link = {
        "webUrl": "https://example.com/pr/1",
        "applicationName": "GitHub",
        "displayName": "PR 1",
        "externalId": "pr-1",
    }
    steps = [{"displayName": "one"}, {"displayName": "two", "isChecked": True}]
    body = {"title": "Review", "linkedResources": [link], "checklistItems": steps}
    created = await api.post(tasks_url, json=body)
    assert created.status_code == 201
    task = created.json()
    assert "linkedResources" not in task
    links = (await api.get(f"{tasks_url}/{task['id']}/linkedResources")).json()["value"]
    assert links == [{"id": links[0]["id"], **link}]
    listed = (await api.get(f"{tasks_url}/{task['id']}/checklistItems")).json()["value"]
    # Which order real Graph returns them in is not known, so none is pinned down here.
    found = sorted((step["displayName"], step["isChecked"]) for step in listed)
    assert found == [("one", False), ("two", True)]
    assert len({step["id"] for step in listed}) == 2


def test_add_task_normalizes_like_post(fake):
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(
        list_id,
        "Seeded",
        importance="high",
        status="completed",
        dueDateTime=at("2026-12-05T15:30:00", CST),
        body={"content": "note", "contentType": "text"},
        categories=["Home"],
        linkedResources=[{"webUrl": "https://example.com"}],
    )
    task = fake.task(task_id)
    assert (task["title"], task["importance"], task["categories"]) == ("Seeded", "high", ["Home"])
    assert task["dueDateTime"] == utc("2026-12-04T16:00:00.0000000")
    assert task["completedDateTime"] == utc("2026-12-03T00:00:00.0000000")
    assert [link["webUrl"] for link in task["linkedResources"]] == ["https://example.com"]
    assert task["checklistItems"] == task["attachments"] == []

    for bad in ({"title": ""}, {"title": "x", "importance": "urgent"}, {"title": "x", "nope": 1}):
        with pytest.raises(Fault):
            fake.add_task(list_id, **bad)
    with pytest.raises(Fault):
        fake.add_task(GHOST, "orphan")
    assert fake.tasks_in(list_id) == [task]


async def test_patch_updates_fields_and_bumps_last_modified(fake, api):
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(list_id, "old", importance="low")
    url = f"/me/todo/lists/{list_id}/tasks/{task_id}"
    fake.now = NOW + timedelta(hours=2)
    patched = await api.patch(url, json={"title": "new", "body": {"content": "note"}})
    assert patched.status_code == 200
    task = patched.json()
    assert (task["id"], task["title"], task["importance"]) == (task_id, "new", "low")
    assert task["body"] == {"content": "note", "contentType": "text"}
    assert task["createdDateTime"] == STAMP
    assert task["lastModifiedDateTime"] == "2026-12-03T10:30:15.1234560Z"
    assert (await api.get(url)).json() == task
    assert fake.task(task_id)["title"] == "new"


async def test_rejected_patch_changes_nothing(fake, api):
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(list_id, "old", dueDateTime=at("2026-12-05T00:00:00"))
    before = dict(fake.task(task_id))
    url = f"/me/todo/lists/{list_id}/tasks/{task_id}"
    fake.now = NOW + timedelta(hours=2)
    for body in (
        {"title": "new", "importance": "urgent"},
        {"title": "new", "dueDateTime": at("2026-12-06T00:00:00", "Nowhere")},
        {"title": "new", "status": "completed", "nope": True},
        {"title": "new", "linkedResources": [{"webUrl": "https://example.com"}]},
        {"title": "new", "checklistItems": []},
        {"title": "new", "body": None},
        {"title": "new", "categories": None},
        {"title": None},
        "new",
    ):
        assert error_of(await api.patch(url, json=body)) == (400, "BadRequest"), body
    assert fake.task(task_id) == before


async def test_patching_null_clears_optional_fields(fake, api):
    list_id = fake.add_list("Tasks")
    optional = {
        "dueDateTime": at("2026-12-05T00:00:00", CST),
        "startDateTime": at("2026-12-01T00:00:00", CST),
        "reminderDateTime": at("2026-12-05T09:00:00", CST),
        "recurrence": recurring("daily", "2026-12-05", CST),
    }
    task_id = fake.add_task(list_id, "t", **optional)
    url = f"/me/todo/lists/{list_id}/tasks/{task_id}"
    assert set(optional) <= set((await api.get(url)).json())

    cleared = await api.patch(url, json=dict.fromkeys(optional))
    assert cleared.status_code == 200
    task = cleared.json()
    assert not set(optional) & set(task)
    assert None not in task.values()
    assert (await api.get(url)).json() == task
    assert (await api.patch(url, json={"dueDateTime": None})).status_code == 200  # already clear


async def test_clearing_the_due_date_of_a_recurring_task_ends_its_recurrence(fake, api):
    """What real Graph did: 200, and afterwards the due date and the recurrence are both gone."""
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(
        list_id,
        "t",
        dueDateTime=at("2026-12-05T00:00:00", CST),
        recurrence=recurring("daily", "2026-12-05", CST),
    )
    url = f"/me/todo/lists/{list_id}/tasks/{task_id}"

    cleared = await api.patch(url, json={"title": "renamed", "dueDateTime": None})
    assert cleared.status_code == 200
    task = cleared.json()
    assert task["title"] == "renamed"
    assert not {"dueDateTime", "recurrence"} & set(task)
    assert (await api.get(url)).json() == task

    # It is a plain task from then on: completing it leaves no copy behind.
    done = (await api.patch(url, json={"status": "completed"})).json()
    assert (done["id"], done["status"]) == (task_id, "completed")
    assert [stored["id"] for stored in fake.tasks_in(list_id)] == [task_id]


async def test_task_delete(fake, api):
    list_id = fake.add_list("Tasks")
    keep, drop = fake.add_task(list_id, "keep"), fake.add_task(list_id, "drop")
    deleted = await api.delete(f"/me/todo/lists/{list_id}/tasks/{drop}")
    assert (deleted.status_code, deleted.content) == (204, b"")
    assert [task["id"] for task in fake.tasks_in(list_id)] == [keep]
    with pytest.raises(KeyError):
        fake.task(drop)
    assert (await api.delete(f"/me/todo/lists/{list_id}/tasks/{drop}")).status_code == 404
