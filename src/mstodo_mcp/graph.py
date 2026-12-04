"""Microsoft Graph HTTP client: bearer auth, throttling retries, paging and a concurrency cap."""

from collections.abc import Awaitable, Callable

import anyio
import httpx
from anyio import to_thread

BASE_URL = "https://graph.microsoft.com/v1.0"
TIMEOUT_SECONDS = 30.0
MAX_ATTEMPTS = 4  # per request, counting the first try; spent only on RETRY_STATUSES
MAX_WAIT_SECONDS = 60.0  # longest single wait between attempts
RETRY_STATUSES = {429, 503, 504}


class GraphError(Exception):
    """Microsoft Graph answered a request with an error status."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"Graph API error {status} ({code}): {message}")
        self.status = status
        self.code = code
        self.message = message


class Graph:
    """Async client for the Graph v1.0 API.

    ``get_token(force_refresh)`` is a blocking callable that returns an access token. It runs in
    a worker thread, and whatever it raises propagates unchanged.
    """

    def __init__(
        self,
        get_token: Callable[[bool], str],
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = anyio.sleep,
        max_concurrency: int = 4,
    ) -> None:
        self._get_token = get_token
        self._sleep = sleep
        # Graph allows 4 concurrent requests per mailbox. A request keeps its slot through its
        # retries and waits, so a throttled client backs off as a whole.
        self._slots = anyio.Semaphore(max_concurrency)
        self._client = httpx.AsyncClient(
            base_url=BASE_URL, transport=transport, timeout=TIMEOUT_SECONDS
        )

    async def request(
        self, method: str, url: str, *, params: dict | None = None, json: dict | None = None
    ) -> dict | None:
        """Send one request and return its JSON body, or None for 204 No Content.

        ``url`` is a path below the v1.0 root (``/me/todo/lists``) or an absolute
        ``@odata.nextLink`` that Graph returned.
        """
        if httpx.URL(url).host and not url.startswith(f"{BASE_URL}/"):
            raise ValueError(f"{url!r} is not a Microsoft Graph v1.0 URL; no token is sent to it.")
        async with self._slots:
            response = await self._send(method, url, params, json)
        if response.status_code == 204:
            return None
        try:
            return response.json()
        except ValueError as error:  # a captive portal or a proxy answered in Graph's place
            problem = f"the answer to {method} (HTTP {response.status_code}) was not JSON"
            raise httpx.RemoteProtocolError(problem, request=response.request) from error

    async def get_all(self, url: str, *, params: dict | None = None) -> list[dict]:
        """GET a whole collection, following ``@odata.nextLink`` from page to page."""
        items: list[dict] = []
        while url:
            page = await self.request("GET", url, params=params)
            items.extend(page["value"])
            url, params = page.get("@odata.nextLink"), None  # the link carries its own query
        return items

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _send(
        self, method: str, url: str, params: dict | None, json: dict | None
    ) -> httpx.Response:
        """Send until Graph accepts the request or the error is not worth another try."""
        token = await to_thread.run_sync(self._get_token, False)
        refreshed = reconnected = False
        attempt = 1
        while True:
            headers = {"Authorization": f"Bearer {token}"}
            try:
                # ``params or None``: an empty dict would strip the query from a nextLink.
                response = await self._client.request(
                    method, url, params=params or None, json=json, headers=headers
                )
            except httpx.TransportError:
                # Only a GET is safe to repeat; a write may have been applied before the
                # connection broke.
                if method != "GET" or reconnected:
                    raise
                reconnected = True
                continue
            status = response.status_code
            if response.is_success:
                return response
            if status == 401 and not refreshed:
                refreshed = True
                token = await to_thread.run_sync(self._get_token, True)
            elif status == 504 and (
                method in ("POST", "PATCH") or (method == "DELETE" and attempt == MAX_ATTEMPTS)
            ):
                # The gateway gave up waiting and Graph may have carried the request out: sent
                # again, a POST could make a second task. A DELETE is sent again, as one that meets
                # its own work answers 404; when its last attempt gets a 504 too, nothing says
                # whether it was carried out.
                raise httpx.ReadTimeout(
                    f"Graph answered {method} with 504 Gateway Timeout: "
                    "the request may or may not have been carried out",
                    request=response.request,
                )
            elif status in RETRY_STATUSES:
                wait = _retry_after(response, attempt)
                if attempt == MAX_ATTEMPTS:
                    raise _gave_up(response, wait)
                await self._sleep(min(wait, MAX_WAIT_SECONDS))
                attempt += 1
            else:
                raise GraphError(status, *_error_details(response))


def _retry_after(response: httpx.Response, attempt: int) -> float:
    """Seconds to wait before the next attempt: the Retry-After header, else 1, 2, 4, ..."""
    try:
        return max(0.0, float(response.headers["Retry-After"]))
    except (KeyError, ValueError):  # no header, or an HTTP date instead of seconds
        return float(2 ** (attempt - 1))


def _error_details(response: httpx.Response) -> tuple[str, str]:
    """The code and message of a Graph error body, with a fallback for any other body."""
    try:
        error = response.json()["error"]
        return error["code"], error["message"]
    except (ValueError, KeyError, TypeError):
        return "UnknownError", response.text[:200] or response.reason_phrase


def _gave_up(response: httpx.Response, wait: float) -> GraphError:
    """The error for a request that was still throttled on its last attempt."""
    status, (code, _) = response.status_code, _error_details(response)
    if status == 429:
        problem = "Throttled by Microsoft Graph"
    else:
        problem = "Microsoft Graph is temporarily unavailable"
    advice = f"gave up after {MAX_ATTEMPTS} attempts. Retry in {wait:g} seconds."
    return GraphError(status, code, f"{problem}; {advice}")
