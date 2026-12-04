"""Task queries in the fake Graph service: paging, $top and $skip, $filter, rejected options."""

import pytest
from fake_helpers import (
    BASE,
    CST,
    api_fixture,  # noqa: F401
    at,
    error_of,
    fake_fixture,  # noqa: F401
    ids_of,
)

pytestmark = pytest.mark.anyio


async def test_tasks_page_by_ten_with_absolute_next_links(fake, api):
    list_id = fake.add_list("Tasks")
    ids = [fake.add_task(list_id, f"task {n}") for n in range(25)]
    pages, url = [], f"/me/todo/lists/{list_id}/tasks"
    while url:
        page = (await api.get(url)).json()
        pages.append([task["id"] for task in page["value"]])
        url = page.get("@odata.nextLink")
        assert url is None or url.startswith(f"{BASE}/me/todo/lists/{list_id}/tasks?")
    assert pages == [ids[:10], ids[10:20], ids[20:]]


async def test_top_and_skip_select_a_window(fake, api):
    list_id = fake.add_list("Tasks")
    ids = [fake.add_task(list_id, f"task {n}") for n in range(10)]
    url = f"/me/todo/lists/{list_id}/tasks"
    window = (await api.get(url, params={"$top": 3, "$skip": 4})).json()
    assert [task["id"] for task in window["value"]] == ids[4:7]
    assert await ids_of(api, window["@odata.nextLink"]) == ids[7:10]  # $top carries over

    assert await ids_of(api, url, **{"$skip": 9}) == ids[9:]
    assert await ids_of(api, url, **{"$skip": 30}) == []
    exact = (await api.get(url, params={"$top": 5, "$skip": 5})).json()
    assert len(exact["value"]) == 5
    assert "@odata.nextLink" not in exact


async def test_top_is_capped_at_max_top(fake, api):
    list_id = fake.add_list("Tasks")
    ids = [fake.add_task(list_id, f"task {n}") for n in range(105)]
    url = f"/me/todo/lists/{list_id}/tasks"
    first = (await api.get(url, params={"$top": 500})).json()
    assert [task["id"] for task in first["value"]] == ids[:100]
    rest = (await api.get(first["@odata.nextLink"])).json()
    assert [task["id"] for task in rest["value"]] == ids[100:]
    assert "@odata.nextLink" not in rest

    fake.page_size, fake.max_top = 2, 3
    assert await ids_of(api, url) == ids[:2]
    assert await ids_of(api, url, **{"$top": 50}) == ids[:3]


async def test_filter_supports_exactly_two_status_clauses(fake, api):
    list_id = fake.add_list("Tasks")
    url = f"/me/todo/lists/{list_id}/tasks"
    fresh = fake.add_task(list_id, "fresh")
    busy = fake.add_task(list_id, "busy", status="inProgress")
    done = fake.add_task(list_id, "done", status="completed")
    assert await ids_of(api, url, **{"$filter": "status ne 'completed'"}) == [fresh, busy]
    assert await ids_of(api, url, **{"$filter": "status eq 'completed'"}) == [done]
    for clause in (
        "status eq 'notStarted'",
        "status ne 'Completed'",
        "STATUS NE 'completed'",
        "status ne completed",
        "importance eq 'high'",
        "status ne 'completed' and importance eq 'high'",
        "",
    ):
        response = await api.get(url, params={"$filter": clause})
        assert error_of(response) == (400, "BadRequest"), clause


def since(value: str) -> dict[str, str]:
    return {"$filter": f"status eq 'completed' and completedDateTime/dateTime ge '{value}'"}


async def test_completed_tasks_can_be_filtered_by_the_stamp_of_their_completion(fake, api):
    """As on real Graph: a value without zone or fraction, compared with the stored UTC value."""
    list_id = fake.add_list("Tasks")
    url, done = f"/me/todo/lists/{list_id}/tasks", {"status": "completed"}
    fake.add_task(list_id, "open")
    early = fake.add_task(
        list_id, "early", **done, completedDateTime=at("2026-12-01T09:00:00", CST)
    )
    plain = fake.add_task(list_id, "plain", **done)  # midnight UTC of the fake's day, 12-03
    late = fake.add_task(list_id, "late", **done, completedDateTime=at("2026-12-04T00:00:00", CST))
    stamps = [
        fake.task(task_id)["completedDateTime"]["dateTime"] for task_id in (early, plain, late)
    ]
    assert stamps == [
        f"2026-{stamp}.0000000" for stamp in ("11-30T16:00:00", "12-03T00:00:00", "12-03T16:00:00")
    ]
    for value, expected in (
        ("2026-11-30T16:00:00", [early, plain, late]),
        ("2026-11-30T16:00:01", [plain, late]),
        ("2026-12-03T00:00:00", [plain, late]),
        ("2026-12-03T00:00:01", [late]),
        ("2026-12-03T16:00:01", []),
    ):
        assert await ids_of(api, url, **since(value)) == expected, value


async def test_the_filter_by_completion_is_taken_in_the_one_form_that_was_seen(fake, api):
    list_id = fake.add_list("Tasks")
    url = f"/me/todo/lists/{list_id}/tasks"
    fake.add_task(list_id, "done", status="completed")
    for clause in (
        "completedDateTime/dateTime ge '2026-12-03T00:00:00'",  # real Graph takes it; unused here
        "status ne 'completed' and completedDateTime/dateTime ge '2026-12-03T00:00:00'",
        "status eq 'completed' and completedDateTime/dateTime gt '2026-12-03T00:00:00'",
        "status eq 'completed' and completedDateTime/dateTime ge '2026-12-03T00:00:00Z'",
        "status eq 'completed' and completedDateTime/dateTime ge '2026-12-03T00:00:00.0000000'",
        "status eq 'completed' and completedDateTime/dateTime ge '2026-12-03'",
        "status eq 'completed' and completedDateTime/dateTime ge 2026-12-03T00:00:00",
        "status eq 'completed' and completedDateTime ge '2026-12-03T00:00:00'",
        "completedDateTime/dateTime ge '2026-12-03T00:00:00' and status eq 'completed'",
    ):
        response = await api.get(url, params={"$filter": clause})
        assert error_of(response) == (400, "BadRequest"), clause


async def test_a_filter_by_completion_survives_the_next_link(fake, api):
    list_id = fake.add_list("Tasks")
    done = [fake.add_task(list_id, f"done {n}", status="completed") for n in range(15)]
    url = f"/me/todo/lists/{list_id}/tasks"
    first = (await api.get(url, params=since("2026-12-03T00:00:00"))).json()
    assert [task["id"] for task in first["value"]] == done[:10]
    assert await ids_of(api, first["@odata.nextLink"]) == done[10:]


async def test_filter_applies_before_paging_and_survives_the_next_link(fake, api):
    list_id = fake.add_list("Tasks")
    pending = []
    for n in range(15):
        pending.append(fake.add_task(list_id, f"open {n}"))
        fake.add_task(list_id, f"done {n}", status="completed")
    first = (
        await api.get(
            f"/me/todo/lists/{list_id}/tasks", params={"$filter": "status ne 'completed'"}
        )
    ).json()
    assert [task["id"] for task in first["value"]] == pending[:10]
    assert await ids_of(api, first["@odata.nextLink"]) == pending[10:]


@pytest.mark.parametrize("option", ["$orderby", "$select", "$search", "$count", "$expand"])
async def test_unreliable_query_options_are_rejected_on_every_request(fake, api, option):
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(list_id, "t")
    tasks_url = f"/me/todo/lists/{list_id}/tasks"
    task_url = f"{tasks_url}/{task_id}"
    params = {option: "title"}
    responses = [
        await api.get("/me/todo/lists", params=params),
        await api.get("/me/todo/lists/delta", params=params),
        await api.get(f"/me/todo/lists/{list_id}", params=params),
        await api.get(tasks_url, params=params),
        await api.get(tasks_url, params={"$top": 5, **params}),
        await api.get(task_url, params=params),
        await api.get(f"{task_url}/checklistItems", params=params),
        await api.get(f"{task_url}/linkedResources", params=params),
        await api.get(f"{task_url}/attachments", params=params),
        await api.post("/me/todo/lists", params=params, json={"displayName": "New"}),
        await api.post(tasks_url, params=params, json={"title": "new"}),
        await api.patch(task_url, params=params, json={"title": "changed"}),
        await api.delete(task_url, params=params),
    ]
    assert [error_of(response) for response in responses] == [(400, "BadRequest")] * len(responses)
    assert [task["title"] for task in fake.tasks_in(list_id)] == ["t"]
    assert fake.list_named("New") is None


async def test_query_options_are_rejected_where_they_are_not_supported(fake, api):
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(list_id, "t")
    tasks_url = f"/me/todo/lists/{list_id}/tasks"
    for url, params in [
        ("/me/todo/lists", {"$top": 5}),
        ("/me/todo/lists", {"$filter": "isOwner eq true"}),
        ("/me/todo/lists/delta", {"$top": 5}),
        (f"{tasks_url}/{task_id}/checklistItems", {"$skip": 1}),
        (tasks_url, {"$top": 0}),
        (tasks_url, {"$top": "ten"}),
        (tasks_url, {"$top": "-1"}),
        (tasks_url, {"$skip": "-1"}),
        (tasks_url, {"$skip": "1.5"}),
        (tasks_url, {"top": 5}),
        (tasks_url, {"$skiptoken": 5}),
    ]:
        assert error_of(await api.get(url, params=params)) == (400, "BadRequest"), (url, params)
