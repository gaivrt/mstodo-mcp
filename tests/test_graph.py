"""The Graph HTTP client, exercised against the fake Graph service."""

import threading

import anyio
import httpx
import pytest
from fake_graph import FakeGraph

from mstodo_mcp.graph import Graph, GraphError

pytestmark = pytest.mark.anyio

LISTS = "/me/todo/lists"
GHOST = "A" * 120  # well-formed id that does not exist


class LoginRequired(Exception):
    """Stands in for whatever the real token provider raises."""


class Flaky(httpx.AsyncBaseTransport):
    """Fails the first ``failures`` requests with ``error``, then forwards to the fake."""

    def __init__(self, fake: FakeGraph, failures: int, error: type[Exception] = httpx.ConnectError):
        self.inner, self.failures, self.error, self.attempts = fake.transport, failures, error, 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.attempts += 1
        if self.attempts <= self.failures:
            raise self.error("connection lost", request=request)
        return await self.inner.handle_async_request(request)


class Gate(httpx.AsyncBaseTransport):
    """Holds every request until ``open`` is set and counts how many have arrived."""

    def __init__(self, fake: FakeGraph) -> None:
        self.inner, self.arrived, self.open = fake.transport, 0, anyio.Event()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.arrived += 1
        await self.open.wait()
        return await self.inner.handle_async_request(request)


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph()


@pytest.fixture
def sleeps() -> list[float]:
    """Every wait the client asked for; nothing really sleeps."""
    return []


@pytest.fixture
async def connect(fake: FakeGraph, sleeps: list[float]):
    """Build clients for the fake (or a given transport); they are closed after the test."""
    clients = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    def connect(transport=None, get_token=fake.get_token, **options) -> Graph:
        transport = transport or fake.transport
        clients.append(Graph(get_token, transport=transport, sleep=sleep, **options))
        return clients[-1]

    yield connect
    for client in clients:
        await client.aclose()


@pytest.fixture
def graph(connect) -> Graph:
    return connect()


# --- plain requests -----------------------------------------------------------------------


async def test_get_returns_the_parsed_json(fake, graph):
    list_id = fake.add_list("Tasks", wellknown="defaultList")
    assert await graph.request("GET", f"{LISTS}/{list_id}") == fake.list_named("Tasks")
    assert fake.requests == [("GET", f"{LISTS}/{list_id}", {}, None)]


async def test_json_body_and_params_are_sent(fake, graph):
    list_id = fake.add_list("Tasks")
    created = await graph.request("POST", f"{LISTS}/{list_id}/tasks", json={"title": "Buy milk"})
    assert created["title"] == "Buy milk"
    assert fake.task(created["id"])["status"] == "notStarted"
    assert fake.requests[-1].json == {"title": "Buy milk"}

    fake.add_task(list_id, "done", status="completed")
    params = {"$filter": "status ne 'completed'", "$top": 5}
    page = await graph.request("GET", f"{LISTS}/{list_id}/tasks", params=params)
    assert [task["title"] for task in page["value"]] == ["Buy milk"]
    assert fake.requests[-1].params == {"$filter": "status ne 'completed'", "$top": "5"}


async def test_no_content_returns_none(fake, graph):
    list_id = fake.add_list("Old")
    assert await graph.request("DELETE", f"{LISTS}/{list_id}") is None
    assert fake.list_named("Old") is None


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="<html>Sign in to the hotel Wi-Fi</html>"),  # a captive portal
        httpx.Response(201, text=""),
        httpx.Response(200, content=b"\xff\xfe\x00"),  # not even text
    ],
)
async def test_a_success_that_is_not_json_is_a_broken_answer_not_a_parser_error(connect, response):
    """For a write that means: it may or may not have been carried out."""
    graph = connect(httpx.MockTransport(lambda request: response))
    with pytest.raises(httpx.RemoteProtocolError) as caught:
        await graph.request("PATCH", f"{LISTS}/{GHOST}", json={"displayName": "x"})
    assert str(caught.value) == f"the answer to PATCH (HTTP {response.status_code}) was not JSON"


async def test_absolute_graph_urls_are_requested_as_they_are(fake, graph):
    list_id = fake.add_list("Tasks")
    ids = [fake.add_task(list_id, f"task {n}") for n in range(12)]
    first = await graph.request("GET", f"{LISTS}/{list_id}/tasks")
    assert first["@odata.nextLink"].startswith("https://graph.microsoft.com/v1.0/me/todo/lists/")
    rest = await graph.request("GET", first["@odata.nextLink"])
    assert [task["id"] for task in rest["value"]] == ids[10:]


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/v1.0/me/todo/lists",
        "https://graph.microsoft.com.example.com/v1.0/me/todo/lists",
        "http://graph.microsoft.com/v1.0/me/todo/lists",
        "https://graph.microsoft.com/beta/me/todo/lists",
        "//example.com/me/todo/lists",
    ],
)
async def test_the_token_is_never_sent_outside_the_graph_api(fake, connect, url):
    tokens = []
    graph = connect(get_token=lambda force: tokens.append(force) or fake.get_token(force))
    with pytest.raises(ValueError, match="not a Microsoft Graph v1.0 URL"):
        await graph.request("GET", url)
    assert (tokens, fake.requests) == ([], [])


async def test_requests_time_out_after_thirty_seconds(fake, connect):
    timeouts = []

    async def spy(request: httpx.Request) -> httpx.Response:
        timeouts.append(request.extensions["timeout"])
        return await fake.transport.handle_async_request(request)

    await connect(httpx.MockTransport(spy)).request("GET", LISTS)
    assert timeouts == [{"connect": 30.0, "read": 30.0, "write": 30.0, "pool": 30.0}]


async def test_aclose_closes_the_http_client(fake):
    graph = Graph(fake.get_token, transport=fake.transport)
    assert await graph.request("GET", LISTS) == {"value": []}
    await graph.aclose()
    with pytest.raises(RuntimeError):
        await graph.request("GET", LISTS)


def test_a_client_can_be_built_before_the_event_loop_starts(fake):
    graph = Graph(fake.get_token, transport=fake.transport)

    async def main() -> dict:
        try:
            return await graph.request("GET", LISTS)
        finally:
            await graph.aclose()

    assert anyio.run(main) == {"value": []}


# --- errors -------------------------------------------------------------------------------


async def test_error_responses_raise_graph_error(fake, graph, sleeps):
    with pytest.raises(GraphError) as caught:
        await graph.request("GET", f"{LISTS}/{GHOST}")
    error = caught.value
    assert (error.status, error.code) == (404, "ErrorItemNotFound")
    assert error.message == "The specified object was not found in the store."
    assert str(error) == f"Graph API error 404 (ErrorItemNotFound): {error.message}"
    assert (len(fake.requests), sleeps) == (1, [])


async def test_other_server_errors_are_not_retried(fake, graph, sleeps):
    fake.fail_next(500)
    with pytest.raises(GraphError) as caught:
        await graph.request("GET", LISTS)
    assert (caught.value.status, caught.value.code) == (500, "InternalServerError")
    assert (len(fake.requests), sleeps) == (1, [])


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(502, text="<html>Bad Gateway</html>"),
        httpx.Response(502, text="x" * 5000),  # only the start of a long body is quoted
        httpx.Response(400, json={"message": "no error envelope"}),
        httpx.Response(400, json=["unexpected"]),
        httpx.Response(403),
    ],
)
async def test_errors_without_a_graph_error_body_still_raise_graph_error(connect, response):
    graph = connect(httpx.MockTransport(lambda request: response))
    with pytest.raises(GraphError) as caught:
        await graph.request("GET", LISTS)
    error = caught.value
    assert (error.status, error.code) == (response.status_code, "UnknownError")
    assert error.message == (response.text[:200] or response.reason_phrase)
    assert str(error) == f"Graph API error {error.status} (UnknownError): {error.message}"


# --- throttling and temporary outages -----------------------------------------------------


async def test_throttled_request_waits_for_retry_after_then_succeeds(fake, graph, sleeps):
    fake.add_list("Tasks")
    fake.fail_next(429, retry_after=7)
    page = await graph.request("GET", LISTS)
    assert [item["displayName"] for item in page["value"]] == ["Tasks"]
    assert sleeps == [7]
    assert len(fake.requests) == 2


async def test_throttling_without_retry_after_backs_off_exponentially(fake, graph, sleeps):
    fake.fail_next(429, times=3)
    assert await graph.request("GET", LISTS) == {"value": []}
    assert sleeps == [1, 2, 4]
    assert len(fake.requests) == 4


@pytest.mark.parametrize("status", [429, 503])  # neither is an answer to a request carried out
async def test_throttled_writes_are_retried_too(fake, graph, sleeps, status):
    fake.fail_next(status, retry_after=2)
    created = await graph.request("POST", LISTS, json={"displayName": "Work"})
    assert created["displayName"] == "Work"
    assert sleeps == [2]
    assert [record.method for record in fake.requests] == ["POST", "POST"]
    assert len((await graph.request("GET", LISTS))["value"]) == 1  # created exactly once

    fake.fail_next(status, retry_after=3)
    renamed = await graph.request("PATCH", f"{LISTS}/{created['id']}", json={"displayName": "Job"})
    assert (renamed["displayName"], sleeps) == ("Job", [2, 3])


@pytest.mark.parametrize("method", ["POST", "PATCH"])
async def test_a_write_answered_504_is_not_sent_again_and_may_have_been_carried_out(
    fake, graph, sleeps, method
):
    """The gateway gave up waiting: a second POST could make a second task."""
    fake.fail_next(504, retry_after=0)
    with pytest.raises(httpx.TransportError) as caught:
        await graph.request(method, f"{LISTS}/{GHOST}", json={"displayName": "x"})
    assert isinstance(caught.value, httpx.ReadTimeout)
    assert str(caught.value) == (
        f"Graph answered {method} with 504 Gateway Timeout: "
        "the request may or may not have been carried out"
    )
    assert ([record.method for record in fake.requests], sleeps) == ([method], [])


@pytest.mark.parametrize("method", ["GET", "DELETE"])
async def test_a_read_or_a_delete_answered_504_is_sent_again(fake, graph, sleeps, method):
    list_id = fake.add_list("Old")
    fake.fail_next(504, retry_after=0)
    await graph.request(method, f"{LISTS}/{list_id}")
    assert ([record.method for record in fake.requests], sleeps) == ([method, method], [0])


async def test_a_delete_answered_504_to_the_last_attempt_may_have_been_carried_out(
    fake, graph, sleeps
):
    """No attempt met the 404 of work done, and none was refused: nothing says which it was."""
    list_id = fake.add_list("Old")
    fake.fail_next(504, retry_after=0, times=4)
    with pytest.raises(httpx.TransportError) as caught:
        await graph.request("DELETE", f"{LISTS}/{list_id}")
    assert isinstance(caught.value, httpx.ReadTimeout)
    assert str(caught.value) == (
        "Graph answered DELETE with 504 Gateway Timeout: "
        "the request may or may not have been carried out"
    )
    assert ([record.method for record in fake.requests], sleeps) == (["DELETE"] * 4, [0, 0, 0])


async def test_a_delete_answered_503_to_the_last_attempt_was_not_carried_out(fake, graph, sleeps):
    list_id = fake.add_list("Old")
    fake.fail_next(503, retry_after=0, times=4)
    with pytest.raises(GraphError) as caught:
        await graph.request("DELETE", f"{LISTS}/{list_id}")
    assert caught.value.status == 503 and "unavailable" in caught.value.message.lower()
    assert ([record.method for record in fake.requests], sleeps) == (["DELETE"] * 4, [0, 0, 0])


async def test_gives_up_after_four_throttled_attempts(fake, graph, sleeps):
    fake.fail_next(429, times=4)
    with pytest.raises(GraphError) as caught:
        await graph.request("GET", LISTS)
    error = caught.value
    assert (error.status, error.code) == (429, "TooManyRequests")
    assert "throttled" in error.message.lower()
    assert "4 attempts" in error.message
    assert "in 8 seconds" in error.message  # the wait that would have come next
    assert str(error) == f"Graph API error 429 (TooManyRequests): {error.message}"
    assert sleeps == [1, 2, 4]
    assert len(fake.requests) == 4
    assert await graph.request("GET", LISTS) == {"value": []}  # the next request starts afresh


async def test_waits_are_capped_but_the_error_reports_the_real_retry_after(fake, graph, sleeps):
    fake.fail_next(429, retry_after=300, times=4)
    with pytest.raises(GraphError) as caught:
        await graph.request("GET", LISTS)
    assert sleeps == [60, 60, 60]
    assert "throttled" in caught.value.message.lower()
    assert "in 300 seconds" in caught.value.message


@pytest.mark.parametrize("status", [503, 504])
async def test_temporary_outages_are_retried_like_throttling(fake, graph, sleeps, status):
    fake.fail_next(status, retry_after=3)
    fake.fail_next(status, times=2)
    assert await graph.request("GET", LISTS) == {"value": []}
    assert sleeps == [3, 2, 4]
    assert len(fake.requests) == 4

    fake.fail_next(status, times=4)
    with pytest.raises(GraphError) as caught:
        await graph.request("GET", LISTS)
    assert caught.value.status == status
    assert "unavailable" in caught.value.message.lower()
    assert "in 8 seconds" in caught.value.message
    assert len(fake.requests) == 8


async def test_unreadable_retry_after_falls_back_to_backoff(connect, sleeps):
    replies = [
        httpx.Response(429, headers={"Retry-After": "Fri, 04 Dec 2026 10:00:00 GMT"}),
        httpx.Response(429, headers={"Retry-After": "-5"}),
        httpx.Response(429, headers={"Retry-After": "1.5"}),
        httpx.Response(200, json={"value": []}),
    ]
    graph = connect(httpx.MockTransport(lambda request: replies.pop(0)))
    assert await graph.request("GET", LISTS) == {"value": []}
    assert sleeps == [1, 0, 1.5]


async def test_without_an_injected_sleep_the_client_sleeps_for_real(fake):
    graph = Graph(fake.get_token, transport=fake.transport)
    fake.fail_next(429, retry_after=0)
    assert await graph.request("GET", LISTS) == {"value": []}
    assert len(fake.requests) == 2
    await graph.aclose()


# --- authentication -----------------------------------------------------------------------


async def test_expired_token_is_refreshed_once_and_the_request_retried(fake, connect, sleeps):
    calls = []
    graph = connect(get_token=lambda force: calls.append(force) or fake.get_token(force))
    fake.expire_token()
    assert await graph.request("GET", LISTS) == {"value": []}
    assert calls == [False, True]
    assert (len(fake.requests), sleeps) == (2, [])

    assert await graph.request("GET", LISTS) == {"value": []}
    assert calls == [False, True, False]  # no forced refresh while the token works


async def test_a_token_that_stays_rejected_raises_after_one_refresh(fake, connect):
    calls = []
    graph = connect(get_token=lambda force: calls.append(force) or "revoked")
    with pytest.raises(GraphError) as caught:
        await graph.request("GET", LISTS)
    assert (caught.value.status, caught.value.code) == (401, "InvalidAuthenticationToken")
    assert calls == [False, True]
    assert len(fake.requests) == 2


@pytest.mark.parametrize(("fails_on", "sent"), [(False, 0), (True, 1)])
async def test_token_provider_errors_propagate_unchanged(fake, connect, fails_on, sent):
    failure = LoginRequired("sign in first")

    def get_token(force_refresh: bool) -> str:
        if force_refresh is fails_on:
            raise failure
        return "stale"

    with pytest.raises(LoginRequired) as caught:
        await connect(get_token=get_token).request("GET", LISTS)
    assert caught.value is failure
    assert len(fake.requests) == sent


async def test_the_blocking_token_provider_runs_off_the_event_loop(fake, connect):
    threads = []
    graph = connect(
        get_token=lambda force: threads.append(threading.get_ident()) or fake.get_token()
    )
    await graph.request("GET", LISTS)
    assert threads and threading.get_ident() not in threads


# --- paging -------------------------------------------------------------------------------


async def test_get_all_follows_next_links_without_resending_params(fake, graph):
    list_id = fake.add_list("Tasks")
    ids = [fake.add_task(list_id, f"task {n}") for n in range(25)]
    fake.add_task(list_id, "done", status="completed")
    query = {"$filter": "status ne 'completed'"}
    with anyio.fail_after(5):
        tasks = await graph.get_all(f"{LISTS}/{list_id}/tasks", params=query)
    assert [task["id"] for task in tasks] == ids
    assert [record.params for record in fake.requests] == [
        query,
        {**query, "$skip": "10"},
        {**query, "$skip": "20"},
    ]


async def test_get_all_of_short_and_empty_collections(fake, graph):
    list_id = fake.add_list("Tasks")
    assert await graph.get_all(f"{LISTS}/{list_id}/tasks") == []
    task_id = fake.add_task(list_id, "only")
    assert [task["id"] for task in await graph.get_all(f"{LISTS}/{list_id}/tasks")] == [task_id]
    assert len(fake.requests) == 2


async def test_get_all_enumerates_lists_through_delta(fake, graph):
    ids = [fake.add_list(f"List {n}") for n in range(12)]
    fake.partial_lists = 3
    with anyio.fail_after(5):
        lists = await graph.get_all(f"{LISTS}/delta")
    assert [item["id"] for item in lists] == ids
    assert len(fake.requests) == 3
    assert len(await graph.get_all(LISTS)) == 3  # the incomplete listing delta works around


async def test_get_all_survives_throttling_between_pages(fake, graph, sleeps):
    list_id = fake.add_list("Tasks")
    ids = [fake.add_task(list_id, f"task {n}") for n in range(15)]
    first = await graph.request("GET", f"{LISTS}/{list_id}/tasks")
    fake.fail_next(429, retry_after=1)
    assert [task["id"] for task in await graph.get_all(first["@odata.nextLink"])] == ids[10:]
    assert sleeps == [1]


# --- transport errors ---------------------------------------------------------------------


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ReadTimeout])
async def test_get_is_retried_once_after_a_transport_error(fake, connect, sleeps, error):
    fake.add_list("Tasks")
    flaky = Flaky(fake, failures=1, error=error)
    page = await connect(flaky).request("GET", LISTS)
    assert len(page["value"]) == 1
    assert (flaky.attempts, sleeps) == (2, [])


async def test_get_gives_up_after_a_second_transport_error(fake, connect):
    flaky = Flaky(fake, failures=2)
    graph = connect(flaky)
    with pytest.raises(httpx.ConnectError):
        await graph.request("GET", LISTS)
    assert (flaky.attempts, fake.requests) == (2, [])
    assert await graph.request("GET", LISTS) == {"value": []}  # the allowance is per request


@pytest.mark.parametrize("method", ["POST", "PATCH", "DELETE"])
async def test_writes_are_not_retried_after_a_transport_error(fake, connect, method):
    flaky = Flaky(fake, failures=1, error=httpx.ReadTimeout)
    with pytest.raises(httpx.ReadTimeout):
        await connect(flaky).request(method, f"{LISTS}/{GHOST}", json={"displayName": "x"})
    assert (flaky.attempts, fake.requests) == (1, [])


# --- concurrency --------------------------------------------------------------------------


@pytest.mark.parametrize(("options", "limit"), [({}, 4), ({"max_concurrency": 2}, 2)])
async def test_in_flight_requests_never_exceed_the_limit(fake, connect, options, limit):
    gate = Gate(fake)
    graph = connect(gate, **options)
    with anyio.fail_after(10):
        async with anyio.create_task_group() as tg:
            for _ in range(20):
                tg.start_soon(graph.request, "GET", LISTS)
            while gate.arrived < limit:
                await anyio.sleep(0.01)
            await anyio.sleep(0.1)  # anything beyond the limit would have arrived by now
            held_back_at = gate.arrived
            gate.open.set()
    assert held_back_at == limit
    assert gate.arrived == len(fake.requests) == 20
    assert fake.peak_in_flight == limit


async def test_a_failed_request_gives_its_slot_back(fake, connect):
    graph = connect(max_concurrency=1)
    with anyio.fail_after(10):
        for _ in range(2):
            with pytest.raises(GraphError):
                await graph.request("GET", f"{LISTS}/{GHOST}")
        assert await graph.request("GET", LISTS) == {"value": []}


async def test_a_throttled_request_keeps_its_slot_while_it_waits(fake, sleeps):
    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        await anyio.sleep(0.02)  # give the other request every chance to jump the queue

    graph = Graph(fake.get_token, transport=fake.transport, sleep=sleep, max_concurrency=1)
    fake.fail_next(429, times=2)
    with anyio.fail_after(10):
        async with anyio.create_task_group() as tg:
            tg.start_soon(graph.request, "GET", LISTS)
            tg.start_soon(graph.request, "GET", f"{LISTS}/delta")
    await graph.aclose()
    assert [record.path for record in fake.requests] == [LISTS, LISTS, LISTS, f"{LISTS}/delta"]
    assert sleeps == [1, 2]
