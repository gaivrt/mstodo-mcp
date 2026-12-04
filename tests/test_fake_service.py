"""The fake Graph service as a whole: tokens, injected failures, bookkeeping, routes and ids."""

import os
import re
from datetime import UTC, datetime

import anyio
import httpx
import pytest
from fake_graph import FakeGraph
from fake_helpers import (
    BASE,
    GHOST,
    api_fixture,  # noqa: F401
    error_of,
    fake_fixture,  # noqa: F401
)

pytestmark = pytest.mark.anyio


def test_defaults():
    before = datetime.now(UTC)
    fake = FakeGraph()
    assert before <= fake.now <= datetime.now(UTC)
    assert (fake.page_size, fake.max_top, fake.partial_lists) == (10, 100, None)
    assert (fake.requests, fake.peak_in_flight) == ([], 0)
    assert isinstance(fake.transport, httpx.MockTransport)


async def test_requests_need_a_valid_bearer_token(fake):
    fake.add_list("Tasks")
    token = fake.get_token()
    async with httpx.AsyncClient(transport=fake.transport, base_url=BASE) as anonymous:
        for headers in ({}, {"Authorization": "Bearer nope"}, {"Authorization": token}):
            response = await anonymous.get("/me/todo/lists", headers=headers)
            assert error_of(response) == (401, "InvalidAuthenticationToken")
        accepted = await anonymous.get(
            "/me/todo/lists", headers={"Authorization": f"Bearer {token}"}
        )
        assert accepted.status_code == 200


async def test_expired_token_stays_stale_until_force_refreshed(fake, api):
    stale = fake.get_token()
    fake.expire_token()
    assert fake.get_token() == fake.get_token(False) == stale
    assert error_of(await api.get("/me/todo/lists")) == (401, "InvalidAuthenticationToken")

    fresh = fake.get_token(True)
    assert fresh != stale
    assert fake.get_token() == fresh
    response = await api.get("/me/todo/lists", headers={"Authorization": f"Bearer {fresh}"})
    assert response.status_code == 200


async def test_every_refreshed_token_stays_valid_until_expiry(fake, api):
    # Concurrent refreshes must not invalidate each other, as with real access tokens.
    tokens = [fake.get_token(), fake.get_token(True), fake.get_token(True)]
    assert len(set(tokens)) == 3
    for token in tokens:
        response = await api.get("/me/todo/lists", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200
    fake.expire_token()
    for token in tokens:
        response = await api.get("/me/todo/lists", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401


async def test_fail_next_injects_failures_then_recovers(fake, api):
    fake.fail_next(429, retry_after=7, times=2)
    fake.fail_next(503)
    first, second, third, fourth = [await api.get("/me/todo/lists") for _ in range(4)]
    assert (first.status_code, first.headers["Retry-After"]) == (429, "7")
    assert (second.status_code, second.headers["Retry-After"]) == (429, "7")
    assert third.status_code == 503
    assert "Retry-After" not in third.headers
    assert set(third.json()["error"]) == {"code", "message"}
    assert fourth.status_code == 200


async def test_injected_failures_come_before_the_auth_check_and_touch_nothing(fake, api):
    fake.expire_token()
    fake.fail_next(504)
    response = await api.post("/me/todo/lists", json={"displayName": "Work"})
    assert response.status_code == 504
    assert fake.list_named("Work") is None


async def test_every_request_is_recorded(fake, api):
    list_id = fake.add_list("Tasks")
    tasks_url = f"/me/todo/lists/{list_id}/tasks"
    await api.get(tasks_url, params={"$top": 5, "$filter": "status ne 'completed'"})
    await api.post("/me/todo/lists", json={"displayName": "Work"})
    fake.fail_next(503)
    await api.delete(f"/me/todo/lists/{list_id}")
    assert fake.requests == [
        ("GET", tasks_url, {"$top": "5", "$filter": "status ne 'completed'"}, None),
        ("POST", "/me/todo/lists", {}, {"displayName": "Work"}),
        ("DELETE", f"/me/todo/lists/{list_id}", {}, None),
    ]
    record = fake.requests[1]
    assert (record.method, record.path, record.params, record.json) == tuple(record)


async def test_peak_in_flight_counts_overlapping_requests(fake, api):
    await api.get("/me/todo/lists")
    await api.get("/me/todo/lists")
    assert fake.peak_in_flight == 1
    async with anyio.create_task_group() as tg:
        for _ in range(5):
            tg.start_soon(api.get, "/me/todo/lists")
    assert fake.peak_in_flight == 5


async def test_unknown_routes_fail_loudly(fake, api):
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(list_id, "t")
    task_url = f"/me/todo/lists/{list_id}/tasks/{task_id}"
    for method, url in [
        ("GET", "/me/messages"),
        ("GET", "/me/todo"),
        ("PUT", f"/me/todo/lists/{list_id}"),
        ("POST", task_url),
        ("POST", f"{task_url}/attachments"),
        ("GET", f"{task_url}/checklistItems/{GHOST}"),
        ("GET", "https://graph.microsoft.com/beta/me/todo/lists"),
        ("GET", "https://graph.microsoft.com/me/todo/lists"),
    ]:
        assert error_of(await api.request(method, url)) == (501, "NotImplemented"), (method, url)


async def test_missing_ids_are_item_not_found(fake, api):
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(list_id, "t")
    step_id = fake.add_step(list_id, task_id, "step")
    lists, task_url = "/me/todo/lists", f"/me/todo/lists/{list_id}/tasks/{task_id}"
    for method, url in [
        ("GET", f"{lists}/{GHOST}"),
        ("PATCH", f"{lists}/{GHOST}"),
        ("DELETE", f"{lists}/{GHOST}"),
        ("GET", f"{lists}/{GHOST}/tasks"),
        ("POST", f"{lists}/{GHOST}/tasks"),
        ("GET", f"{lists}/{list_id}/tasks/{GHOST}"),
        ("PATCH", f"{lists}/{list_id}/tasks/{GHOST}"),
        ("DELETE", f"{lists}/{list_id}/tasks/{GHOST}"),
        ("GET", f"{lists}/{GHOST}/tasks/{task_id}"),  # right task, no such list
        ("GET", f"{lists}/{list_id}/tasks/{GHOST}/checklistItems"),
        ("POST", f"{lists}/{list_id}/tasks/{GHOST}/linkedResources"),
        ("GET", f"{lists}/{list_id}/tasks/{GHOST}/attachments"),
        ("PATCH", f"{task_url}/checklistItems/{GHOST}"),
        ("DELETE", f"{task_url}/checklistItems/{GHOST}"),
        ("PATCH", f"{task_url}/linkedResources/{step_id}"),  # a step is not a link
        ("DELETE", f"{task_url}/linkedResources/{GHOST}"),
    ]:
        body = {"title": "x"} if method in ("POST", "PATCH") else None
        response = await api.request(method, url, json=body)
        assert error_of(response) == (404, "ErrorItemNotFound"), (method, url)
    assert fake.task(task_id)["title"] == "t"
    assert len(fake.task(task_id)["checklistItems"]) == 1


async def test_a_task_addressed_through_a_list_it_is_not_in_is_an_invalid_request(fake, api):
    """What real Graph answered: 400, not the 404 of a task that does not exist anywhere."""
    list_id, other = fake.add_list("Tasks"), fake.add_list("Other")
    task_id = fake.add_task(list_id, "t")
    url = f"/me/todo/lists/{other}/tasks/{task_id}"
    for method in ("GET", "PATCH", "DELETE"):
        body = {"title": "x"} if method == "PATCH" else None
        response = await api.request(method, url, json=body)
        assert error_of(response) == (400, "invalidRequest"), method
        message = response.json()["error"]["message"]
        assert message == "Parent folder specified does not contain a Task with given Id"
    assert fake.task(task_id)["title"] == "t"
    assert fake.tasks_in(other) == []


def test_ids_look_like_real_graph_ids(fake):
    list_id = fake.add_list("Tasks")
    task_id = fake.add_task(list_id, "t")
    ids = [list_id, task_id, fake.add_list("Other")]
    ids += [fake.add_task(list_id, f"task {n}") for n in range(200)]
    ids.append(fake.add_step(list_id, task_id, "step"))
    ids.append(fake.add_link(list_id, task_id, url="https://example.com"))
    ids.append(fake.add_attachment(list_id, task_id, name="a.txt", size=1))
    assert len(set(ids)) == len(ids)
    for item_id in ids:
        assert len(item_id) == 120
        assert re.fullmatch(r"[A-Za-z0-9_-]+=", item_id)
    # Like real ids they share a long prefix and a constant tail: only the middle differs.
    assert len(os.path.commonprefix(ids)) >= 100
    assert {item_id[-4:] for item_id in ids} == {"AAA="}
