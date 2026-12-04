"""The watch that every server under test sends through: it must see what Graph gets wrong.

Each wrong request here is one that real Graph answered with 200 or 201 and a due date that was
not asked for, or one that was never tried on it.
"""

import pytest
import write_rules
from fake_graph import FakeGraph
from fake_helpers import GHOST, kept
from server_harness import NOW, ok, repeating, serve, wall

from mstodo_mcp import schedule
from mstodo_mcp.graph import Graph, GraphError

pytestmark = pytest.mark.anyio

PLAIN = {"title": "Call dentist", "dueDateTime": wall("2026-12-04")}
DAILY = PLAIN | {"recurrence": kept("daily", "2026-12-04")}
RULE = repeating("2026-12-07")["recurrence"]
NO_DUE = "a recurrence without dueDateTime"
RANGE = "a recurrence whose range is not noEnd, from the due date, in its zone"
ONTO_REPEATING = "a dueDateTime onto a task that repeats"
NOTHING_TO_END = "recurrence null onto a task that does not repeat"


def ranged(**span) -> dict:
    """The fields of a daily task due Mon 2026-12-07 with ``span`` laid over its range.

    A key given as None is left out of the range.
    """
    fields = repeating("2026-12-07")
    laid = fields["recurrence"]["range"] | span
    fields["recurrence"]["range"] = {key: value for key, value in laid.items() if value is not None}
    return fields


@pytest.mark.parametrize(
    ("body", "held"),
    [
        (repeating("2026-12-07") | {"title": "Water plants"}, None),  # a new task that repeats
        (repeating("2026-12-07", zone="Antarctica/Troll"), None),  # a zone without a Windows name
        (repeating("2026-12-04"), PLAIN),  # onto a plain task
        ({"dueDateTime": wall("2026-12-07")}, PLAIN),
        ({"dueDateTime": None}, PLAIN),
        ({"dueDateTime": None}, DAILY),  # takes the recurrence away as well
        ({"recurrence": None}, DAILY),
        ({"dueDateTime": None, "recurrence": None, "title": "Ring"}, DAILY),
        ({"status": "completed"}, DAILY),
        ({"title": "No due date"}, None),
    ],
)
def test_what_graph_takes_as_asked_breaks_no_rule(body, held):
    assert write_rules.broken(body, held) == []


@pytest.mark.parametrize(
    ("body", "held", "rules"),
    [
        ({"recurrence": RULE}, None, [NO_DUE]),  # Graph makes it due at midnight UTC
        ({"recurrence": RULE}, PLAIN, [NO_DUE]),
        ({"dueDateTime": None, "recurrence": RULE}, PLAIN, [NO_DUE]),
        (ranged(recurrenceTimeZone=None), None, [RANGE]),  # due a day later, east of UTC
        (ranged(recurrenceTimeZone="UTC"), None, [RANGE]),
        (ranged(startDate="2026-12-06"), None, [RANGE]),  # right for a daily rule only
        (ranged(type="endDate", endDate="2027-01-01"), None, [RANGE]),
        ({"dueDateTime": wall("2026-12-07")}, DAILY, [ONTO_REPEATING]),  # the date does not move
        (repeating("2026-12-07"), DAILY, [ONTO_REPEATING]),  # due a day after the old date
        ({"dueDateTime": wall("2026-12-07"), "recurrence": None}, DAILY, [ONTO_REPEATING]),
        ({"recurrence": None}, PLAIN, [NOTHING_TO_END]),  # never tried on real Graph
        ({"dueDateTime": None, "recurrence": None}, PLAIN, [NOTHING_TO_END]),
        (ranged(recurrenceTimeZone=None), DAILY, [RANGE, ONTO_REPEATING]),
    ],
)
def test_what_graph_gets_wrong_or_was_never_asked_breaks_a_rule(body, held, rules):
    assert write_rules.broken(body, held) == rules


async def test_the_watch_holds_each_request_against_the_task_as_it_is_at_that_moment():
    fake = FakeGraph(now=NOW)
    tasks = f"/me/todo/lists/{fake.add_list('Tasks', wellknown='defaultList')}/tasks"
    late, unruly = {"dueDateTime": wall("2026-12-10")}, {"title": "Rent", "recurrence": RULE}
    graph = Graph(fake.get_token, transport=write_rules.watched(fake, fake.transport))
    try:
        task = await graph.request("POST", tasks, json={"title": "Water"} | repeating("2026-12-07"))
        path = f"{tasks}/{task['id']}"
        await graph.request("GET", path)
        assert write_rules.SEEN == []
        await graph.request("PATCH", path, json=late)  # it repeats: the date would not move
        await graph.request("PATCH", path, json={"dueDateTime": None})
        await graph.request("PATCH", path, json=late)  # now it does not repeat
        with pytest.raises(GraphError):  # no such task: nothing to hold the request against
            await graph.request("PATCH", f"{tasks}/{GHOST}", json={"recurrence": None})
        await graph.request("POST", tasks, json=unruly)
    finally:
        await graph.aclose()
    seen, write_rules.SEEN[:] = list(write_rules.SEEN), []  # these were sent on purpose
    assert seen == [
        f"PATCH /v1.0{path} sent {ONTO_REPEATING}: {late}",
        f"POST /v1.0{tasks} sent {NO_DUE}: {unruly}",
    ]


async def test_a_server_that_fell_back_to_a_range_without_its_zone_is_seen_and_says_so_itself(
    tmp_path, monkeypatch
):
    """What was written before: Graph takes it and holds the task a day or two later.

    The server tells by the task that comes back, whatever it sent; the watch tells by the request.
    """
    fake = FakeGraph(now=NOW)
    fake.add_list("Tasks", wellknown="defaultList")
    as_asked = schedule.written

    def zoneless(due, rule, zone):
        fields = as_asked(due, rule, zone)
        if rule:
            del fields["recurrence"]["range"]["recurrenceTimeZone"]
        return fields

    monkeypatch.setattr(schedule, "written", zoneless)
    server = serve(fake, tmp_path)
    water = {"title": "Water", "due": "today", "repeat": "daily"}
    line = (await ok(server, "create_tasks", tasks=[water])).split("\n")[2]
    handle, created = line.split("  ", 1)
    assert created == (
        "Water  (due Sat 2026-12-05, tomorrow; repeats)  [Tasks]  + Graph returned (due Sat "
        "2026-12-05, repeating every day) where (due Fri 2026-12-04, repeating every day) was "
        "sent: check the task with get_tasks"
    )
    less = {"task": handle, "due": "2026-12-10", "repeat": "every 2 days"}
    assert (await ok(server, "update_tasks", updates=[less])).split("\n")[2] == (
        f"{handle}  Water  (due Sat 2026-12-12; repeats)  [Tasks]  + Graph returned (due Sat "
        "2026-12-12, repeating every 2 days) where (due Thu 2026-12-10, repeating every 2 days) "
        "was sent: check the task with get_tasks"
    )
    seen, write_rules.SEEN[:] = list(write_rules.SEEN), []
    assert [request.split(" ")[0] for request in seen] == ["POST", "PATCH"]
    assert all(f" sent {RANGE}: " in request for request in seen)
