"""What a server under test must never send for a due date or a repetition, seen as it is sent.

Real Graph takes each of these requests and then holds another due date than the one asked for,
so a test that passes while its server sends one proves nothing. server_harness.serve passes every
request of its server through ``watched``; conftest fails the test in which one broke a rule. The
probe tests build no server: the probe sends such requests on purpose.
"""

import json
import re

import httpx
from fake_graph import FakeGraph

TASK = re.compile(r"/v1\.0/me/todo/lists/[^/]+/tasks/([^/]+)")
SEEN: list[str] = []  # the requests of the running test that broke a rule


def broken(body: dict, held: dict | None) -> list[str]:
    """The rules that a POST or PATCH with ``body`` breaks.

    ``held`` is the task that a PATCH changes, as it is at that moment; None for a new task.
    """
    due, rule = body.get("dueDateTime"), body.get("recurrence")
    repeats = bool(held and held.get("recurrence"))
    rules = []
    if rule and not due:
        rules.append("a recurrence without dueDateTime")
    elif rule and rule.get("range") != {
        "type": "noEnd",
        "startDate": due["dateTime"][:10],
        "recurrenceTimeZone": due["timeZone"],
    }:
        rules.append("a recurrence whose range is not noEnd, from the due date, in its zone")
    if due and repeats:
        rules.append("a dueDateTime onto a task that repeats")
    if held is not None and "recurrence" in body and rule is None and not repeats:
        rules.append("recurrence null onto a task that does not repeat")
    return rules


def watched(fake: FakeGraph, transport: httpx.AsyncBaseTransport) -> httpx.MockTransport:
    """``transport`` with every request looked at first: what breaks a rule is added to SEEN."""

    async def handle(request: httpx.Request) -> httpx.Response:
        if request.method in ("POST", "PATCH"):
            task = TASK.fullmatch(request.url.path)
            try:
                held = fake.task(task[1]) if task else None
            except KeyError:  # the task is gone: nothing to hold the request against
                held = None
            body = json.loads(request.content)
            SEEN.extend(
                f"{request.method} {request.url.path} sent {rule}: {body}"
                for rule in broken(body, held)
            )
        return await transport.handle_async_request(request)

    return httpx.MockTransport(handle)
