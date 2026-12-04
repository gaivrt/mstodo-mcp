"""The live probe's request helper: the write guard, what may be read, the throttle retries."""

import httpx
import live_probe
import pytest
from fake_helpers import (
    api_fixture,  # noqa: F401
    fake_fixture,  # noqa: F401
)
from probe_http import PREFIX, Refused, Session
from probe_report import GRAPH, LISTS, scrub

pytestmark = pytest.mark.anyio

OUTSIDE = [
    ("POST", "/me/todo/lists/{other}/tasks", {"title": "x"}),
    ("PATCH", "/me/todo/lists/{other}/tasks/{task}", {"title": "x"}),
    ("DELETE", "/me/todo/lists/{other}/tasks/{task}", None),
    ("DELETE", "/me/todo/lists/{other}", None),
    ("PATCH", "/me/todo/lists/{other}", {"displayName": "mstodo-mcp probe taken over"}),
    ("POST", "/me/todo/lists", {"displayName": "mstodo-mcp probe a second list"}),
    ("DELETE", "/me/todo/lists/{temp}/../{other}", None),
    ("DELETE", "/me/todo/lists/{temp}/tasks/../../{other}", None),
    ("DELETE", "/me/todo/lists/{temp}/./../{other}", None),
    ("POST", "/me/todo/lists/{temp}x/tasks", {"title": "x"}),
    ("DELETE", "/me/todo/lists/{temp}?x=/tasks", None),
    ("DELETE", "/me/todo/lists/{temp}#/../{other}", None),
    ("DELETE", "/me/todo/lists/{temp}/%2e%2e/{other}", None),
    ("DELETE", "/me/todo/lists/{temp}\\..\\{other}", None),
    ("PATCH", "/me/todo/lists/{temp}", {"displayName": "renamed without the prefix"}),
    ("PATCH", "/me/todo/lists/{temp}", None),
    ("PUT", "/me/todo/lists/{temp}/tasks/{task}", {"title": "x"}),
    ("DELETE", "https://graph.microsoft.com/v1.0/me/todo/lists/{other}", None),
    ("DELETE", "https://evil.example/me/todo/lists/{temp}", None),
    ("DELETE", "/me/outlook/masterCategories/1", None),
    ("POST", "/me/sendMail", {}),
]


def quiet(text: str) -> None:
    """An output sink for sessions whose output does not matter."""


async def session_with_temp_list(api: httpx.AsyncClient) -> Session:
    """A session that has created its temp list, as the probe has after its first request."""
    s = Session(api, quiet)
    reply = await s.request("POST", LISTS, json={"displayName": f"{PREFIX}guard"})
    s.temp_id, s.temp_name = reply.id, f"{PREFIX}guard"
    return s


@pytest.mark.parametrize(("method", "path", "body"), OUTSIDE)
async def test_a_write_outside_the_temp_list_raises_and_nothing_is_sent(
    fake, api, method, path, body
):
    other = fake.add_list("PRIVATE-LIST-NAME")
    task = fake.add_task(other, "PRIVATE-TASK-TITLE")
    s = await session_with_temp_list(api)
    sent = list(fake.requests)
    with pytest.raises(Refused, match="is not a write inside the probe's temporary list") as info:
        await s.request(method, path.format(other=other, task=task, temp=s.temp_id), json=body)
    assert fake.requests == sent
    assert s.sent == 1
    assert other not in scrub(str(info.value))  # as the report would show the message
    assert [item["title"] for item in fake.tasks_in(other)] == ["PRIVATE-TASK-TITLE"]


async def test_the_printing_helpers_go_through_the_same_guard(fake, api):
    other = fake.add_list("PRIVATE-LIST-NAME")
    s = await session_with_temp_list(api)
    printed: list[str] = []
    s.out = printed.append
    with pytest.raises(Refused):
        await s.call("DELETE", f"{LISTS}/{other}")
    s.temp_id = other  # even a session that lost track of its list cannot rename it away
    with pytest.raises(Refused):
        await s.call("PATCH", s.temp_path, json={"displayName": "Groceries"})
    assert [record.method for record in fake.requests] == ["POST"]
    assert fake.list_named("PRIVATE-LIST-NAME")["id"] == other
    assert printed[0] == "DELETE /me/todo/lists/{list}"


async def test_before_the_temp_list_exists_only_its_creation_may_be_written(fake, api):
    s = Session(api, quiet)
    refused = [
        ("POST", LISTS, {"displayName": "Groceries"}),
        ("POST", LISTS, {"displayName": "mstodo-mcp probes"}),
        ("POST", LISTS, {"displayName": None}),
        ("POST", LISTS, None),
        ("POST", f"{LISTS}/", {"displayName": f"{PREFIX}x"}),
        ("PATCH", f"{LISTS}/None", {"displayName": f"{PREFIX}x"}),
        ("DELETE", f"{LISTS}/None", None),
        ("POST", f"{LISTS}/None/tasks", {"title": "x"}),
    ]
    for method, path, body in refused:
        with pytest.raises(Refused):
            await s.request(method, path, json=body)
    assert fake.requests == []

    reply = await s.request("POST", LISTS, json={"displayName": f"{PREFIX}2026-12-03 16:30:15"})
    assert reply.status == 201
    assert len(fake.requests) == 1


async def test_writes_inside_the_temp_list_are_sent(fake, api):
    s = await session_with_temp_list(api)
    task = await s.request("POST", s.tasks, json={"title": "inside"})
    step = await s.request("POST", s.task(task, "checklistItems"), json={"displayName": "step"})
    renamed = await s.request("PATCH", s.temp_path, json={"displayName": f"{PREFIX}renamed"})
    removed = await s.request("DELETE", s.task(task, "checklistItems", step.id))
    gone = await s.request("DELETE", s.temp_path)
    replies = (task, step, renamed, removed, gone)
    assert [reply.status for reply in replies] == [201, 201, 200, 204, 204]
    methods = [record.method for record in fake.requests]
    assert methods == ["POST", "POST", "POST", "PATCH", "DELETE", "DELETE"]


async def test_reads_are_limited_to_to_do_on_the_graph_base(fake, api):
    s = Session(api, quiet)
    for url in (
        "https://evil.example/v1.0/me/todo/lists",
        "https://graph.microsoft.com.evil.example/v1.0/me/todo/lists",
        "https://graph.microsoft.com/beta/me/todo/lists",
        "http://graph.microsoft.com/v1.0/me/todo/lists",
        "/me/messages",
        "/me/todo/listsX",
        "me/todo/lists",
        "/me/todo/lists/../../messages",
        "/me/todo/lists/x/tasks/../../../../messages",
        "https://graph.microsoft.com/v1.0/me/todo/lists/../../../beta/me",
    ):
        with pytest.raises(Refused, match="not a To Do address"):
            await s.request("GET", url)
    assert fake.requests == []
    assert (await s.request("GET", LISTS)).status == 200
    assert (await s.request("GET", f"{GRAPH}/me/todo/lists/delta")).status == 200


@pytest.mark.parametrize(
    ("link", "problem", "requests"),
    [
        ("https://evil.example/v1.0/me/todo/lists?page=2", "points outside the Graph v1.0", 1),
        (f"{GRAPH}/me/todo/lists?$skiptoken=same", "the same nextLink came back twice", 2),
        (17, "points outside the Graph v1.0", 1),
    ],
)
async def test_paging_stops_at_a_link_it_must_not_follow(link, problem, requests):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        return httpx.Response(200, json={"value": [{"id": "a"}], "@odata.nextLink": link})

    transport = httpx.MockTransport(handler)
    headers = {"Authorization": "Bearer secret"}
    async with httpx.AsyncClient(transport=transport, base_url=GRAPH, headers=headers) as client:
        listing = await Session(client, quiet).pages(LISTS)
    assert seen == ["graph.microsoft.com"] * requests  # the token never left for another host
    assert problem in listing.problem
    assert len(listing.items) == requests


async def test_a_read_only_session_refuses_every_write(fake, api):
    name = f"{PREFIX}2026-12-01 10:00:00"
    leftover = fake.add_list(name)
    s = Session(api, quiet, read_only=True)
    with pytest.raises(Refused):
        await s.request("POST", LISTS, json={"displayName": f"{PREFIX}x"})
    with pytest.raises(Refused):
        await s.delete_probe_list({"id": leftover, "displayName": name})
    s.temp_id = leftover
    with pytest.raises(Refused):
        await s.request("DELETE", s.temp_path)
    assert fake.requests == []
    assert fake.list_named(name)["id"] == leftover


@pytest.mark.parametrize(
    "item",
    [
        {"id": "ID", "displayName": "mstodo-mcp probes"},
        {"id": "ID", "displayName": "mstodo-mcp probe"},
        {"id": "ID", "displayName": " mstodo-mcp probe x"},
        {"id": "ID", "displayName": "PRIVATE-LIST-NAME"},
        {"id": "ID", "displayName": None},
        {"id": "ID"},
        {"id": "x/../ID", "displayName": "mstodo-mcp probe x"},
        {"id": "ID?x", "displayName": "mstodo-mcp probe x"},
        {"id": "", "displayName": "mstodo-mcp probe x"},
        {"id": None, "displayName": "mstodo-mcp probe x"},
        {"displayName": "mstodo-mcp probe x"},
    ],
)
async def test_the_cleanup_deletion_refuses_anything_but_a_probe_list(fake, api, item):
    list_id = fake.add_list("PRIVATE-LIST-NAME")
    if isinstance(item.get("id"), str):
        item = item | {"id": item["id"].replace("ID", list_id)}
    with pytest.raises(Refused, match="only a list whose name starts with the probe prefix"):
        await Session(api, quiet).delete_probe_list(item)
    assert fake.requests == []
    assert fake.list_named("PRIVATE-LIST-NAME")["id"] == list_id


@pytest.mark.parametrize(("retry_after", "waited"), [(None, 5), (0, 0), (7, 7), (600, 60)])
async def test_a_throttled_request_waits_for_retry_after_and_is_sent_again(
    fake, api, retry_after, waited
):
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    s = Session(api, quiet, sleep=sleep)
    fake.fail_next(503, retry_after=retry_after)
    reply = await s.request("GET", LISTS)
    assert reply.status == 200
    assert waits == [waited]  # 5 s without the header, never more than 60 s
    assert s.throttled == [(503, None if retry_after is None else str(retry_after))]
    assert s.sent == 2


async def test_a_request_is_retried_at_most_three_times_and_only_when_throttled(fake, api):
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    s = Session(api, quiet, sleep=sleep)
    fake.fail_next(504, retry_after=2, times=4)
    reply = await s.request("GET", LISTS)
    assert reply.status == 504
    assert reply.outcome == "504 GatewayTimeout"
    assert (waits, s.sent) == ([2, 2, 2], 4)
    assert s.throttled == [(504, "2")] * 4

    for status in (500, 502, 401, 404):
        fake.fail_next(status, retry_after=1)
        assert (await s.request("GET", LISTS)).status == status
    assert (waits, s.sent) == ([2, 2, 2], 8)
    assert len(s.throttled) == 4


async def test_the_real_client_is_plain_httpx_on_the_graph_base():
    async with live_probe.make_client("token-value") as client:
        assert str(client.base_url) == "https://graph.microsoft.com/v1.0/"
        assert client.headers["Authorization"] == "Bearer token-value"
        assert client.timeout == httpx.Timeout(30)
        assert client.follow_redirects is False
