"""Task lists in the fake Graph service: plain and delta listings, create, rename, delete."""

import pytest
from fake_helpers import (
    BASE,
    api_fixture,  # noqa: F401
    error_of,
    fake_fixture,  # noqa: F401
)

pytestmark = pytest.mark.anyio


async def test_lists_are_returned_with_their_flags(fake, api):
    tasks = fake.add_list("Tasks", wellknown="defaultList")
    family = fake.add_list("Family", shared=True, owner=False)
    assert (await api.get("/me/todo/lists")).json() == {
        "value": [
            {
                "id": tasks,
                "displayName": "Tasks",
                "isOwner": True,
                "isShared": False,
                "wellknownListName": "defaultList",
            },
            {
                "id": family,
                "displayName": "Family",
                "isOwner": False,
                "isShared": True,
                "wellknownListName": "none",
            },
        ]
    }
    assert fake.list_named("Family")["id"] == family
    assert fake.list_named("Nope") is None


async def test_partial_lists_truncates_the_plain_listing_but_not_delta(fake, api):
    ids = [fake.add_list(f"List {n}") for n in range(12)]
    everything = (await api.get("/me/todo/lists")).json()
    assert [item["id"] for item in everything["value"]] == ids

    fake.partial_lists = 3
    partial = (await api.get("/me/todo/lists")).json()
    assert [item["id"] for item in partial["value"]] == ids[:3]
    assert "@odata.nextLink" not in partial

    pages, url = [], "/me/todo/lists/delta"
    while url:
        page = (await api.get(url)).json()
        pages.append(page)
        url = page.get("@odata.nextLink")
    assert [[item["id"] for item in page["value"]] for page in pages] == [
        ids[:5],
        ids[5:10],
        ids[10:],
    ]
    assert pages[0]["value"][0]["displayName"] == "List 0"
    for page in pages[:-1]:
        assert page["@odata.nextLink"].startswith(f"{BASE}/me/todo/lists/delta?")
        assert "@odata.deltaLink" not in page
    assert pages[-1]["@odata.deltaLink"].startswith(f"{BASE}/me/todo/lists/delta?")


async def test_delta_of_a_full_last_page_ends_with_a_delta_link(fake, api):
    for n in range(5):
        fake.add_list(f"List {n}")
    page = (await api.get("/me/todo/lists/delta")).json()
    assert len(page["value"]) == 5
    assert "@odata.nextLink" not in page
    assert "@odata.deltaLink" in page
    # Following a deltaLink (incremental sync) is not something our code may rely on.
    assert (await api.get(page["@odata.deltaLink"])).status_code == 400


async def test_list_create_read_rename_delete(fake, api):
    created = await api.post("/me/todo/lists", json={"displayName": "Work"})
    assert created.status_code == 201
    work = created.json()
    assert work == {
        "id": work["id"],
        "displayName": "Work",
        "isOwner": True,
        "isShared": False,
        "wellknownListName": "none",
    }
    assert fake.list_named("Work") == work
    url = f"/me/todo/lists/{work['id']}"
    assert (await api.get(url)).json() == work

    renamed = await api.patch(url, json={"displayName": "Job"})
    assert renamed.status_code == 200
    assert renamed.json() == {**work, "displayName": "Job"}
    assert fake.list_named("Work") is None

    deleted = await api.delete(url)
    assert (deleted.status_code, deleted.content) == (204, b"")
    assert error_of(await api.get(url)) == (404, "ErrorItemNotFound")
    assert fake.list_named("Job") is None


async def test_deleting_a_list_deletes_its_tasks(fake, api):
    doomed, kept = fake.add_list("Doomed"), fake.add_list("Kept")
    gone = fake.add_task(doomed, "gone")
    stays = fake.add_task(kept, "stays")
    assert (await api.delete(f"/me/todo/lists/{doomed}")).status_code == 204
    with pytest.raises(KeyError):
        fake.task(gone)
    assert (await api.get(f"/me/todo/lists/{doomed}/tasks")).status_code == 404
    assert (await api.get(f"/me/todo/lists/{doomed}/tasks/{gone}")).status_code == 404
    assert [task["id"] for task in fake.tasks_in(kept)] == [stays]


@pytest.mark.parametrize(
    "body",
    [{}, {"displayName": ""}, {"displayName": 5}, {"displayName": "x", "isShared": True}, ["x"]],
)
async def test_invalid_list_bodies_are_rejected(fake, api, body):
    assert error_of(await api.post("/me/todo/lists", json=body)) == (400, "BadRequest")
    assert (await api.get("/me/todo/lists")).json() == {"value": []}


async def test_invalid_list_patch_changes_nothing(fake, api):
    list_id = fake.add_list("Tasks")
    for body in ({"displayName": ""}, {"displayName": None}, {"wellknownListName": "defaultList"}):
        assert (await api.patch(f"/me/todo/lists/{list_id}", json=body)).status_code == 400
    assert fake.list_named("Tasks")["wellknownListName"] == "none"
