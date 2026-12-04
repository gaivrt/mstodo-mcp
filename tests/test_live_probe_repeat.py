"""The follow-up run (--follow-up) against the fake Graph service: its requests and its frame.

How the fake treats a recurrence is not what these tests are about: they check which requests
the run sends, in which order and where, given the answers it got. The wording of the verdicts
is tested on answers that are written out, in the test_live_probe_repeat_* files; what the
fake makes of a recurrence is held against the real run in test_live_probe_repeat_real.
"""

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
import live_probe
import pytest
from fake_graph import FakeGraph
from fake_helpers import BASE, NOW, fake_fixture  # noqa: F401
from probe_exp_content import LINK
from probe_exp_repeat import follow_up
from test_live_probe import OWNED, TEMP_NAME, TROUBLE, ZONE, list_names, seed, snapshot
from test_live_probe_failures import LOST, Hook, client, lost
from test_live_probe_modes import wire
from test_live_probe_repeat_verdicts import PACIFIC, SENT, WINDOWS

pytestmark = pytest.mark.anyio

LISTS = "/me/todo/lists"
D, IANA = "2026-12-03", "Asia/Shanghai"  # the day of NOW in ZONE, a Thursday
DONE = {"$filter": "status eq 'completed'"}
EXPANDS = ("checklistItems", "checklistItems,linkedResources", "attachments")
PARTS = [
    "1. Repeating tasks on create: rule by request shape",
    "2. PATCH on existing tasks",
    "3. Copying a repeating task",
    "4. Steps in the creating request",
    "5. $expand on a single task",
    "6. The daily rule in a zone west of UTC",
]
ENDED = "Run completed: yes\nTemporary list deleted: yes"


@dataclass
class Exchange:
    """One request of a run and the answer it got; ``path`` is the one below /v1.0."""

    method: str
    path: str
    query: dict[str, str]
    prefer: str | None
    body: object
    status: int
    data: object


async def follow(
    fake: FakeGraph, hook: Hook = lambda request, number: None, now: datetime = NOW
) -> tuple[bool, str, list[Exchange], list[float]]:
    """Run the follow-up; returns its result, its report, its exchanges and the waits it asked.

    ``now`` is the time the run takes for its own.
    """
    lines: list[str] = []
    seen: list[Exchange] = []
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    async def record(response: httpx.Response) -> None:
        request, content = response.request, await response.aread()
        seen.append(
            Exchange(
                request.method,
                request.url.path.removeprefix(httpx.URL(BASE).path),
                dict(request.url.params),
                request.headers.get("Prefer"),
                json.loads(request.content) if request.content else None,
                response.status_code,
                json.loads(content) if content else None,
            )
        )

    async with client(fake, hook) as api:
        api.event_hooks = {"response": [record]}
        more = {"sleep": sleep, "experiments": follow_up()}
        ok = await live_probe.run_probe(api, ZONE, now, lines.append, **more)
    return ok, "\n".join(lines), seen, waits


def midnight(day: str = D, zone: str = WINDOWS) -> dict:
    return {"dateTime": f"{day}T00:00:00", "timeZone": zone}


def rule(pattern: dict, start: str = D, zone: str | None = None) -> dict:
    """The recurrence of a request: a pattern and a range without an end."""
    span = {"type": "noEnd", "startDate": start} | ({"recurrenceTimeZone": zone} if zone else {})
    return {"recurrence": {"pattern": pattern, "range": span}}


def weekly(*days: str) -> dict:
    return {"type": "weekly", "interval": 1, "daysOfWeek": list(days), "firstDayOfWeek": "sunday"}


DAILY = {"type": "daily", "interval": 1}
PATTERNS = {  # the rules of part 1 when D is Thursday 2026-12-03
    "daily": DAILY,
    "every 2 days": {"type": "daily", "interval": 2},
    "weekly on 1 day": weekly("thursday"),
    "weekly on 2 days": weekly("thursday", "saturday"),
    "monthly": {"type": "absoluteMonthly", "interval": 1, "dayOfMonth": 3},
    "yearly": {"type": "absoluteYearly", "interval": 1, "dayOfMonth": 3, "month": 12},
}


def shaped(letter: str, pattern: dict) -> dict:
    """What a case of part 1 sends besides its title: a rule in the request shape ``letter``."""
    due = {"dueDateTime": midnight()}
    return {
        "a": due | rule(pattern),
        "b": due | rule(pattern, zone=WINDOWS),
        "c": due | rule(pattern, "2026-12-02"),
        "d": {"dueDateTime": midnight(zone=IANA)} | rule(pattern, zone=IANA),
        "e": rule(pattern, zone=WINDOWS),
        "f": {"dueDateTime": midnight(zone="UTC")} | rule(pattern),
    }[letter]


def local_day(due: dict) -> str:
    """The calendar date in ZONE of a due date that came back in UTC or in the user's zone."""
    zone = {"UTC": UTC, WINDOWS: ZONE}[due["timeZone"]]
    moment = datetime.fromisoformat(due["dateTime"][:19]).replace(tzinfo=zone)
    return moment.astimezone(ZONE).date().isoformat()


def check_requests(seen: list[Exchange], waits: list[float]) -> None:
    """Every request of a run, in order: each follows from the answers the run got before it."""
    left = iter(seen)

    def take(method: str, path: str, body: object = None, **more: object) -> Exchange:
        got = next(left)
        sent = (got.method, got.path, got.body, got.query, got.prefer)
        assert sent == (method, path, body, more.get("query", {}), more.get("prefer"))
        return got

    temp = f"{LISTS}/{take('POST', LISTS, {'displayName': TEMP_NAME}).data['id']}"
    tasks = f"{temp}/tasks"

    def made(title: str, fields: dict) -> str | None:
        """The creation of a task is next; returns the path of the task if it was created."""
        answer = take("POST", tasks, {"title": title} | fields)
        return f"{tasks}/{answer.data['id']}" if answer.status == 201 else None

    def read(path: str | None, **more: object) -> Exchange | None:
        """A GET of that task is next, unless there is no such task."""
        return take("GET", path, **more) if path else None

    # Part 1: every rule in every shape; a task that was created is read back at once.
    first = {}
    for name, pattern in PATTERNS.items():
        for letter in "abcdef" if name == "daily" else "abc":
            first[name, letter] = made(f"repeat {name} {letter}", shaped(letter, pattern))
            read(first[name, letter])
    # Parts 2 and 3 write shape b, or shape a once the service rejected a shape b of part 1.
    shape = "b" if all(first[name, "b"] for name in PATTERNS) else "a"
    zone = WINDOWS if shape == "b" else None

    # Part 2: seven tasks, each changed with one PATCH and read back if that was accepted.
    plain, later = {"dueDateTime": midnight()}, {"dueDateTime": midnight("2026-12-06")}
    daily = plain | rule(DAILY, zone=zone)
    changes = [
        (plain, rule(DAILY, zone=zone)),
        (plain, daily),
        ({}, daily),
        (daily, later),
        (daily, later | rule(DAILY, "2026-12-06", zone)),
        (daily, rule(weekly("friday"), zone=zone)),
        (daily, {"status": "completed"}),
    ]
    for number, (fields, change) in enumerate(changes, 1):
        path = made(f"patch {number}", fields)
        changed = path is not None and take("PATCH", path, change).status == 200
        if changed:
            read(path)
    if changed:  # the seventh was completed: the completed tasks, once more after a wait
        for _ in range(1 + len(waits)):
            take("GET", tasks, query=DONE)
    read(first["daily", shape], prefer=f'outlook.timezone="{WINDOWS}"')

    # Part 3: a copy is made of what the GET just before it returned.
    for name in ("daily", "weekly on 2 days"):
        source = read(first[name, shape])
        task = source.data if source else {}
        span = (task.get("recurrence") or {}).get("range")
        if not (task.get("dueDateTime") and isinstance(span, dict)):
            continue  # nothing to copy: no task, or one without a due date or a range
        day = local_day(task["dueDateTime"])
        span = span | {"startDate": day, "recurrenceTimeZone": WINDOWS}
        again = {"pattern": task["recurrence"]["pattern"], "range": span}
        read(made(f"copy {name}", {"dueDateTime": midnight(day), "recurrence": again}))

    # Part 4, then part 5 on the task of part 4 or on one it makes itself.
    steps = [{"displayName": name} | ({"isChecked": True} if name == "s3" else {}) for name in SENT]
    inline = made("inline five", {"checklistItems": steps, "linkedResources": [LINK]})
    inline = inline or made("inline five, no link", {"checklistItems": steps})
    if inline:
        take("GET", f"{inline}/checklistItems")
    else:
        inline = made("expand stand-in", {})
        if inline:
            for name in SENT[:2]:
                take("POST", f"{inline}/checklistItems", {"displayName": name})
            take("POST", f"{inline}/linkedResources", LINK)
    for kinds in EXPANDS if inline else ():
        take("GET", inline, query={"$expand": kinds})

    # Part 6, then the cleanup; nothing else was sent.
    for letter, zone in (("a", None), ("b", PACIFIC)):
        west = {"dueDateTime": midnight(zone=PACIFIC)} | rule(DAILY, zone=zone)
        read(made(f"repeat west {letter}", west))
    take("DELETE", temp)
    take("GET", temp)
    assert list(left) == []


async def test_the_follow_up_runs_its_six_parts_and_leaves_the_account_as_it_was(fake):
    seed(fake)
    before = snapshot(fake)
    ok, report, seen, _ = await follow(fake)
    assert ok and [text for text in TROUBLE if text in report] == []
    lines = report.splitlines()
    assert lines[0] == "mstodo-mcp live probe report"
    assert [line for line in lines if line.startswith("== ")] == [
        "== Setup: the temporary list ==",
        *(f"== {part} ==" for part in PARTS),
        "== Cleanup: deleting the temporary list ==",
        "== Summary ==",
    ]
    summary = lines[lines.index("== Summary ==") + 1 :]
    assert [line for line in summary if not line.startswith("  => ")] == [
        *PARTS,
        "Throttled responses (429/503/504): 0",
        f"Requests sent: {len(seen)}",
        "Run completed: yes",
        "Temporary list deleted: yes",
    ]
    assert "(no conclusion" not in report  # every part has something to say
    assert len(seen) == len(fake.requests) <= 90  # the budget of a run
    assert "PRIVATE" not in report
    assert await list_names(fake) == sorted(OWNED)
    assert snapshot(fake) == before


async def test_everything_but_the_creation_of_the_temp_list_happens_inside_it(fake):
    seed(fake)
    _, _, seen, _ = await follow(fake)
    creation, *others = seen
    assert (creation.method, creation.path) == ("POST", LISTS)
    assert creation.body == {"displayName": TEMP_NAME}
    temp = f"{LISTS}/{creation.data['id']}"
    assert all(e.path == temp or e.path.startswith(f"{temp}/tasks") for e in others)  # reads too
    assert [e.method for e in others if e.path == temp] == ["DELETE", "GET"]  # the cleanup
    assert {e.method for e in others} == {"GET", "POST", "PATCH", "DELETE"}


async def test_every_request_follows_from_the_answers_before_it(fake):
    seed(fake)
    ok, report, seen, waits = await follow(fake)
    assert ok and [text for text in TROUBLE if text in report] == []
    check_requests(seen, waits)


async def test_a_network_failure_aborts_the_follow_up_and_the_list_is_still_deleted(fake):
    seed(fake)
    before = snapshot(fake)

    def hook(request: httpx.Request, number: int) -> None:
        if number == 30:
            raise lost(request)

    ok, report, seen, _ = await follow(fake, hook)
    assert not ok and LOST in report
    assert report.endswith("Run completed: NO, it was aborted\nTemporary list deleted: yes")
    assert [e.method for e in seen[30:]] == ["DELETE", "GET"]  # nothing but the cleanup after it
    assert await list_names(fake) == sorted(OWNED)
    assert snapshot(fake) == before


def test_main_follow_up_runs_the_follow_up_alone_and_exits_with_0(fake, monkeypatch, capsys):
    seed(fake)
    before = snapshot(fake)
    asked = wire(monkeypatch, fake)
    assert live_probe.main(["--follow-up"]) == 0
    output = capsys.readouterr().out
    assert output.startswith("mstodo-mcp live probe report\n")
    headings = [line for line in output.splitlines() if line.startswith("== ")]
    assert headings[1:-2] == [f"== {part} ==" for part in PARTS]  # between setup and cleanup
    assert output.endswith(f"{ENDED}\n")
    assert "PRIVATE" not in output
    assert asked == ["Auth", "token(force_refresh=True)"]
    assert asyncio.run(list_names(fake)) == sorted(OWNED)
    assert snapshot(fake) == before


def test_read_only_refuses_the_follow_up_before_any_request(fake, monkeypatch, capsys):
    asked = wire(monkeypatch, fake, read_only=True)
    assert live_probe.main(["--follow-up"]) == 1
    assert capsys.readouterr().out.startswith("Refused: MSTODO_READ_ONLY is set")
    assert asked == [] and fake.requests == []


@pytest.mark.parametrize("other", [["--cleanup"], ["--inspect", "x"]])
def test_the_follow_up_excludes_the_other_modes(fake, monkeypatch, capsys, other):
    asked = wire(monkeypatch, fake)
    with pytest.raises(SystemExit) as stopped:
        live_probe.main(["--follow-up", *other])
    assert stopped.value.code == 2 and "not allowed with argument" in capsys.readouterr().err
    assert asked == [] and fake.requests == []


def test_the_full_probe_keeps_its_own_experiments():
    assert [letter for letter, *_ in live_probe.EXPERIMENTS] == list("ABCDEFGHIJKLMN")
    assert [f"{number}. {title}" for number, title, _ in follow_up()] == PARTS
