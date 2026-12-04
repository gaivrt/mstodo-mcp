"""What hangs off a task in the fake Graph service: checklist items, links and attachments."""

from datetime import timedelta

import pytest
from fake_graph import Fault
from fake_helpers import (
    GHOST,
    NOW,
    STAMP,
    api_fixture,  # noqa: F401
    error_of,
    fake_fixture,  # noqa: F401
)

pytestmark = pytest.mark.anyio


async def test_checklist_item_lifecycle(fake, api):
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(list_id, "t")
    url = f"/me/todo/lists/{list_id}/tasks/{task_id}/checklistItems"
    assert (await api.get(url)).json() == {"value": []}

    created = await api.post(url, json={"displayName": "Pack bags"})
    assert created.status_code == 201
    step = created.json()
    assert step == {
        "id": step["id"],
        "displayName": "Pack bags",
        "isChecked": False,
        "createdDateTime": STAMP,
    }

    fake.now = NOW + timedelta(minutes=5)
    checked = await api.patch(f"{url}/{step['id']}", json={"isChecked": True})
    assert checked.status_code == 200
    checked_at = "2026-12-03T08:35:15.1234560Z"
    assert checked.json() == {**step, "isChecked": True, "checkedDateTime": checked_at}

    fake.now = NOW + timedelta(minutes=9)
    renamed = (await api.patch(f"{url}/{step['id']}", json={"displayName": "Pack"})).json()
    assert renamed == {
        **step,
        "displayName": "Pack",
        "isChecked": True,
        "checkedDateTime": checked_at,
    }
    unchecked = (await api.patch(f"{url}/{step['id']}", json={"isChecked": False})).json()
    assert unchecked == {**step, "displayName": "Pack"}

    second = (await api.post(url, json={"displayName": "Lock up", "isChecked": True})).json()
    assert second["checkedDateTime"] == "2026-12-03T08:39:15.1234560Z"
    assert (await api.get(url)).json() == {"value": [unchecked, second]}
    assert fake.task(task_id)["checklistItems"] == [unchecked, second]
    assert "checklistItems" not in (await api.get(url.removesuffix("/checklistItems"))).json()

    deleted = await api.delete(f"{url}/{step['id']}")
    assert (deleted.status_code, deleted.content) == (204, b"")
    assert (await api.get(url)).json() == {"value": [second]}


async def test_invalid_checklist_bodies_are_rejected(fake, api):
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(list_id, "t")
    step_id = fake.add_step(list_id, task_id, "step")
    url = f"/me/todo/lists/{list_id}/tasks/{task_id}/checklistItems"
    for body in (
        {},
        {"isChecked": True},
        {"displayName": ""},
        {"displayName": 3},
        {"displayName": "x", "isChecked": "yes"},
        {"displayName": "x", "checkedDateTime": STAMP},
        {"title": "x"},
        ["x"],
    ):
        assert error_of(await api.post(url, json=body)) == (400, "BadRequest"), body
    for body in ({"displayName": ""}, {"displayName": None}, {"isChecked": None}, {"id": "x"}):
        assert error_of(await api.patch(f"{url}/{step_id}", json=body)) == (400, "BadRequest"), body
    assert fake.task(task_id)["checklistItems"] == [
        {"id": step_id, "displayName": "step", "isChecked": False, "createdDateTime": STAMP}
    ]


async def test_linked_resource_lifecycle(fake, api):
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(list_id, "t")
    url = f"/me/todo/lists/{list_id}/tasks/{task_id}/linkedResources"
    assert (await api.get(url)).json() == {"value": []}

    body = {"webUrl": "https://example.com/1", "applicationName": "Browser", "displayName": "One"}
    created = await api.post(url, json=body)
    assert created.status_code == 201
    link = created.json()
    assert link == {"id": link["id"], **body, "externalId": None}

    patched = await api.patch(
        f"{url}/{link['id']}", json={"displayName": "Uno", "externalId": "x-1"}
    )
    assert patched.status_code == 200
    renamed = patched.json()
    assert renamed == {**link, "displayName": "Uno", "externalId": "x-1"}
    assert (await api.get(url)).json() == {"value": [renamed]}
    assert fake.task(task_id)["linkedResources"] == [renamed]

    for bad in (
        {"webUrl": 5},
        {"url": "https://example.com"},
        {"id": "x"},
        ["https://example.com"],
    ):
        assert error_of(await api.post(url, json=bad)) == (400, "BadRequest"), bad
        assert error_of(await api.patch(f"{url}/{link['id']}", json=bad)) == (400, "BadRequest"), (
            bad
        )
    assert fake.task(task_id)["linkedResources"] == [renamed]

    deleted = await api.delete(f"{url}/{link['id']}")
    assert (deleted.status_code, deleted.content) == (204, b"")
    assert (await api.get(url)).json() == {"value": []}


async def test_attachments_are_listed_as_metadata_only(fake, api):
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(list_id, "t")
    url = f"/me/todo/lists/{list_id}/tasks/{task_id}"
    assert (await api.get(url)).json()["hasAttachments"] is False
    assert (await api.get(f"{url}/attachments")).json() == {"value": []}

    first = fake.add_attachment(
        list_id, task_id, name="notes.txt", size=120, content_type="text/plain"
    )
    second = fake.add_attachment(list_id, task_id, name="blob.bin", size=4096)
    assert (await api.get(url)).json()["hasAttachments"] is True
    assert "attachments" not in (await api.get(url)).json()
    assert (await api.get(f"{url}/attachments")).json() == {
        "value": [
            {
                "id": first,
                "name": "notes.txt",
                "contentType": "text/plain",
                "size": 120,
                "lastModifiedDateTime": STAMP,
            },
            {
                "id": second,
                "name": "blob.bin",
                "contentType": "application/octet-stream",
                "size": 4096,
                "lastModifiedDateTime": STAMP,
            },
        ]
    }
    assert [item["id"] for item in fake.task(task_id)["attachments"]] == [first, second]
    for method, path in [
        ("GET", first),
        ("DELETE", first),
        ("POST", ""),
        ("POST", "createUploadSession"),
    ]:
        response = await api.request(method, f"{url}/attachments/{path}".rstrip("/"))
        assert error_of(response) == (501, "NotImplemented"), (method, path)


def test_seeding_helpers_build_the_same_objects_as_the_api(fake):
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(list_id, "t")
    open_id = fake.add_step(list_id, task_id, "open")
    done_id = fake.add_step(list_id, task_id, "done", checked=True)
    bare = fake.add_link(list_id, task_id, url="https://example.com/a")
    full = fake.add_link(list_id, task_id, url="https://example.com/b", name="B", app="Browser")
    task = fake.task(task_id)
    assert task["checklistItems"] == [
        {"id": open_id, "displayName": "open", "isChecked": False, "createdDateTime": STAMP},
        {
            "id": done_id,
            "displayName": "done",
            "isChecked": True,
            "createdDateTime": STAMP,
            "checkedDateTime": STAMP,
        },
    ]
    assert task["linkedResources"] == [
        {
            "id": bare,
            "webUrl": "https://example.com/a",
            "applicationName": "",
            "displayName": "",
            "externalId": None,
        },
        {
            "id": full,
            "webUrl": "https://example.com/b",
            "applicationName": "Browser",
            "displayName": "B",
            "externalId": None,
        },
    ]
    assert task["hasAttachments"] is False


def test_seeding_helpers_reject_bad_input(fake):
    list_id, other = fake.add_list("Tasks"), fake.add_list("Other")
    task_id = fake.add_task(list_id, "t")
    for seed in (
        lambda: fake.add_list("Typo", wellknown="default"),
        lambda: fake.add_step(list_id, GHOST, "step"),
        lambda: fake.add_step(other, task_id, "step"),
        lambda: fake.add_step(list_id, task_id, ""),
        lambda: fake.add_link(GHOST, task_id, url="https://example.com"),
        lambda: fake.add_attachment(list_id, GHOST, name="a.txt", size=1),
    ):
        with pytest.raises(Fault):
            seed()
    assert fake.list_named("Typo") is None
    assert fake.task(task_id)["checklistItems"] == []
