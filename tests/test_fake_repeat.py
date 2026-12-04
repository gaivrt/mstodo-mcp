"""Repeating tasks in the fake Graph service, answered as real Graph was seen to answer them.

D is Friday 2026-12-04 and the user's zone China Standard Time (UTC+8), as in the two runs
against the real service that these answers are copied from. A wrong request shape gets the
wrong due date that Graph gave it: that is what makes a product that sends one fail its tests.
"""

from datetime import UTC, datetime

import pytest
from fake_helpers import (
    CST,
    PST,
    api_fixture,  # noqa: F401
    at,
    error_of,
    fake_fixture,  # noqa: F401
    kept,
    recurring,
    utc,
)

pytestmark = pytest.mark.anyio

D = "2026-12-04"
DUE = at(f"{D}T00:00:00", CST)  # D as the product writes a due date
READ = utc("2026-12-03T16:00:00.0000000")  # and as a GET shows it: that midnight as an instant
RULES = [
    ("daily", 1, {}),
    ("daily", 2, {}),
    ("weekly", 1, {"daysOfWeek": ["friday"]}),
    ("weekly", 1, {"daysOfWeek": ["friday", "sunday"]}),
    ("absoluteMonthly", 1, {"dayOfMonth": 4}),
    ("absoluteYearly", 1, {"dayOfMonth": 4, "month": 12}),
]


def shown(day: str, zone: str = CST) -> dict:
    """A due date as the answer to a write shows it for a repeating task."""
    return at(f"{day}T00:00:00.0000000", zone)


async def create(fake, api, **body) -> tuple[dict, dict, str]:
    """POST a task into a new list: the answer, the task as a GET shows it, and its URL."""
    tasks_url = f"/me/todo/lists/{fake.add_list('Tasks')}/tasks"
    created = await api.post(tasks_url, json={"title": "t", **body})
    assert created.status_code == 201, created.text
    url = f"{tasks_url}/{created.json()['id']}"
    return created.json(), (await api.get(url)).json(), url


async def patch(api, url: str, **body) -> tuple[dict, dict]:
    """PATCH a task: the answer, and the task as a GET shows it afterwards."""
    patched = await api.patch(url, json=body)
    assert patched.status_code == 200, patched.text
    return patched.json(), (await api.get(url)).json()


# --- create ------------------------------------------------------------------------------


@pytest.mark.parametrize(("kind", "interval", "named"), RULES)
async def test_a_rule_whose_range_names_the_zone_of_the_due_date_is_due_as_asked(
    fake, api, kind, interval, named
):
    rule = recurring(kind, D, CST, interval=interval, **named)
    answer, read, _ = await create(fake, api, dueDateTime=DUE, recurrence=rule)
    assert answer["dueDateTime"] == shown(D)
    assert answer["recurrence"] == kept(kind, D, CST, interval=interval, **named)
    assert read["dueDateTime"] == READ
    assert read["recurrence"] == kept(kind, D, interval=interval, **named)
    assert read == answer | {"dueDateTime": READ, "recurrence": read["recurrence"]}


async def test_a_zone_can_be_named_by_its_iana_key_in_both_places(fake, api):
    body = {"dueDateTime": at(f"{D}T00:00:00", "Asia/Shanghai")}
    body["recurrence"] = recurring("daily", D, "Asia/Shanghai")
    answer, read, _ = await create(fake, api, **body)
    assert answer["dueDateTime"] == shown(D, "Asia/Shanghai")
    assert answer["recurrence"] == kept("daily", D, "Asia/Shanghai")
    assert (read["dueDateTime"], read["recurrence"]) == (READ, kept("daily", D))


@pytest.mark.parametrize(
    ("interval", "start", "zone", "day", "read"),
    [
        (1, D, CST, "2026-12-05", "2026-12-04T16:00:00.0000000"),  # a day late
        (2, D, CST, "2026-12-06", "2026-12-05T16:00:00.0000000"),  # two days late
        (1, "2026-12-03", CST, D, "2026-12-03T16:00:00.0000000"),  # started the day before
        (2, "2026-12-03", CST, "2026-12-05", "2026-12-04T16:00:00.0000000"),  # still a day late
        (1, D, "UTC", D, "2026-12-04T00:00:00.0000000"),  # 08:00 for the user, not midnight
        (1, D, PST, D, "2026-12-04T08:00:00.0000000"),  # west of UTC it comes out right
    ],
)
async def test_a_daily_rule_without_a_zone_starts_at_midnight_utc(
    fake, api, interval, start, zone, day, read
):
    """The task becomes due on the first midnight, in the due date's zone, from that instant."""
    rule = recurring("daily", start, interval=interval)
    body = {"dueDateTime": at(f"{D}T00:00:00", zone), "recurrence": rule}
    answer, got, _ = await create(fake, api, **body)
    assert answer["dueDateTime"] == shown(day, zone)
    assert answer["recurrence"] == kept("daily", day, zone, interval=interval)
    assert got["dueDateTime"] == utc(read)
    assert got["recurrence"] == kept("daily", day, interval=interval)


@pytest.mark.parametrize(("kind", "interval", "named"), RULES[2:])
@pytest.mark.parametrize("start", [D, "2026-12-03"])
async def test_other_rules_without_a_zone_are_due_on_their_first_day_from_the_start(
    fake, api, start, kind, interval, named
):
    rule = recurring(kind, start, interval=interval, **named)
    answer, read, _ = await create(fake, api, dueDateTime=DUE, recurrence=rule)
    assert (answer["dueDateTime"], read["dueDateTime"]) == (shown(D), READ)
    assert read["recurrence"] == kept(kind, D, interval=interval, **named)


async def test_the_date_of_the_due_date_counts_for_nothing_next_to_a_rule(fake, api):
    """Seen with a rule on Monday and Wednesday written on a Friday: due the Monday after."""
    days = {"daysOfWeek": ["monday", "wednesday"], "firstDayOfWeek": "sunday"}
    answer, read, _ = await create(
        fake, api, dueDateTime=DUE, recurrence=recurring("weekly", D, **days)
    )
    assert answer["dueDateTime"] == shown("2026-12-07")
    assert read["dueDateTime"] == utc("2026-12-06T16:00:00.0000000")
    assert read["recurrence"] == kept("weekly", "2026-12-07", **days)


@pytest.mark.parametrize("zone", [CST, None])
async def test_a_rule_without_a_due_date_is_taken_and_due_at_midnight_utc(fake, api, zone):
    answer, read, _ = await create(fake, api, recurrence=recurring("daily", D, zone))
    assert answer["dueDateTime"] == read["dueDateTime"] == utc(f"{D}T00:00:00.0000000")
    assert answer["recurrence"] == read["recurrence"] == kept("daily", D)


async def test_a_range_without_a_start_date_is_refused_in_real_graphs_words(fake, api):
    tasks_url = f"/me/todo/lists/{fake.add_list('Tasks')}/tasks"
    pattern = {"type": "daily", "interval": 1}
    for span in ({"type": "noEnd"}, {"type": "noEnd", "startDate": "tomorrow"}, None):
        rule = {"pattern": pattern} | ({"range": span} if span else {})
        refused = await api.post(
            tasks_url, json={"title": "t", "dueDateTime": DUE} | {"recurrence": rule}
        )
        assert error_of(refused) == (400, "invalidRequest"), span
        assert refused.json()["error"]["message"] == "Invalid request"
    assert (await api.get(tasks_url)).json() == {"value": []}


@pytest.mark.parametrize(
    "rule",
    [
        recurring("weekly", D, CST),  # names no day
        recurring("weekly", D, CST, daysOfWeek=[]),
        recurring("weekly", D, CST, daysOfWeek=["fri"]),
        recurring("absoluteMonthly", D, CST),
        recurring("absoluteMonthly", D, CST, dayOfMonth=0),  # the filler is no day
        recurring("absoluteYearly", D, CST, dayOfMonth=4),
        recurring("absoluteYearly", D, CST, dayOfMonth=4, month=13),
        recurring("daily", D, "Mars Standard Time"),
        recurring("daily", D, CST, every=2),  # no such property
        recurring("daily", D, CST) | {"range": {"type": "noEnd", "startDate": D, "zone": CST}},
    ],
)
async def test_a_rule_that_names_no_day_or_an_unknown_property_is_rejected(fake, api, rule):
    tasks_url = f"/me/todo/lists/{fake.add_list('Tasks')}/tasks"
    body = {"title": "t", "dueDateTime": DUE, "recurrence": rule}
    assert error_of(await api.post(tasks_url, json=body)) == (400, "BadRequest")
    assert (await api.get(tasks_url)).json() == {"value": []}


@pytest.mark.parametrize(
    "rule",
    [
        recurring("relativeMonthly", D, CST, daysOfWeek=["friday"], index="first"),
        recurring("relativeYearly", D, CST, daysOfWeek=["friday"], index="first", month=12),
        recurring("daily", D, CST) | {"range": {"type": "endDate", "startDate": D, "endDate": D}},
        recurring("daily", D, CST) | {"range": {"type": "numbered", "startDate": D}},
    ],
)
async def test_a_rule_that_graph_takes_and_the_fake_cannot_work_out_is_not_implemented(
    fake, api, rule
):
    tasks_url = f"/me/todo/lists/{fake.add_list('Tasks')}/tasks"
    body = {"title": "t", "dueDateTime": DUE, "recurrence": rule}
    assert error_of(await api.post(tasks_url, json=body)) == (501, "NotImplemented")
    assert (await api.get(tasks_url)).json() == {"value": []}


# --- update ------------------------------------------------------------------------------


@pytest.mark.parametrize("zone", [CST, None])
@pytest.mark.parametrize("before", [{"dueDateTime": DUE}, {}])
async def test_a_rule_patched_without_a_due_date_puts_the_task_at_midnight_utc(
    fake, api, before, zone
):
    """Onto a plain task due D this was seen: due D still, but eight hours late."""
    _, _, url = await create(fake, api, **before)
    answer, read = await patch(api, url, recurrence=recurring("daily", D, zone))
    assert answer["dueDateTime"] == read["dueDateTime"] == utc(f"{D}T00:00:00.0000000")
    assert answer["recurrence"] == read["recurrence"] == kept("daily", D)


async def test_a_rule_patched_alone_onto_a_repeating_task_starts_on_its_first_day_in_utc(fake, api):
    """Seen with a weekly rule on Saturday from D, a Friday, onto a daily task due D."""
    _, _, url = await create(fake, api, dueDateTime=DUE, recurrence=recurring("daily", D, CST))
    weekly = recurring("weekly", D, CST, daysOfWeek=["saturday"], firstDayOfWeek="sunday")
    answer, read = await patch(api, url, recurrence=weekly)
    assert answer["dueDateTime"] == read["dueDateTime"] == utc("2026-12-05T00:00:00.0000000")
    assert answer["recurrence"] == read["recurrence"]
    assert read["recurrence"] == kept("weekly", "2026-12-05", daysOfWeek=["saturday"])


@pytest.mark.parametrize(
    "before", [{"dueDateTime": DUE}, {}, {"dueDateTime": at("2026-11-30T00:00:00", CST)}]
)
async def test_a_due_date_and_a_rule_patched_onto_a_plain_task_are_taken_as_asked(
    fake, api, before
):
    _, _, url = await create(fake, api, **before)
    answer, read = await patch(api, url, dueDateTime=DUE, recurrence=recurring("daily", D, CST))
    assert answer["dueDateTime"] == shown(D)
    assert answer["recurrence"] == kept("daily", D, CST)
    assert (read["dueDateTime"], read["recurrence"]) == (READ, kept("daily", D))


async def test_a_new_due_date_alone_does_not_move_a_repeating_task(fake, api):
    """Seen with D+3 onto a daily task due D: 200, and the task is due on its startDate in UTC."""
    _, _, url = await create(fake, api, dueDateTime=DUE, recurrence=recurring("daily", D, CST))
    answer, read = await patch(api, url, title="moved?", dueDateTime=at("2026-12-07T00:00:00", CST))
    assert answer["title"] == "moved?"
    assert answer["dueDateTime"] == read["dueDateTime"] == utc(f"{D}T00:00:00.0000000")
    assert answer["recurrence"] == read["recurrence"] == kept("daily", D)


async def test_a_due_date_and_a_rule_onto_a_repeating_task_leave_it_a_period_after_its_old_date(
    fake, api
):
    """Seen once, D+3 with a daily rule from D+3 onto a daily task due D: due D+1."""
    _, _, url = await create(fake, api, dueDateTime=DUE, recurrence=recurring("daily", D, CST))
    later = "2026-12-07"
    body = {
        "dueDateTime": at(f"{later}T00:00:00", CST),
        "recurrence": recurring("daily", later, CST),
    }
    answer, read = await patch(api, url, **body)
    assert answer["dueDateTime"] == shown("2026-12-05")
    assert answer["recurrence"] == kept("daily", later, CST)
    assert read["dueDateTime"] == utc("2026-12-04T16:00:00.0000000")
    assert read["recurrence"] == kept("daily", later)


async def test_recurrence_null_ends_the_repetition_and_the_due_date_stays_as_it_is(fake, api):
    _, _, url = await create(fake, api, dueDateTime=DUE, recurrence=recurring("daily", D, CST))
    answer, read = await patch(api, url, recurrence=None)
    assert answer == read
    assert (read["dueDateTime"], "recurrence" in read) == (READ, False)

    # A due date that a rule alone had put at midnight UTC stays there too.
    await patch(api, url, recurrence=recurring("daily", D, CST))
    answer, read = await patch(api, url, recurrence=None)
    assert answer == read
    assert (read["dueDateTime"], "recurrence" in read) == (utc(f"{D}T00:00:00.0000000"), False)


async def test_requests_that_real_graph_was_never_sent_are_not_implemented(fake, api):
    """The product must not send them, so the fake does not pretend to know the answer."""
    _, plain, plain_url = await create(fake, api, dueDateTime=DUE)
    rule = recurring("daily", D, CST)
    _, repeating, url = await create(fake, api, dueDateTime=DUE, recurrence=rule)
    unseen = [
        (plain_url, {"recurrence": None}),  # nothing repeats there
        (plain_url, {"dueDateTime": DUE, "recurrence": None}),
        (plain_url, {"dueDateTime": None, "recurrence": rule}),
        (url, {"dueDateTime": None, "recurrence": rule}),
        (url, {"dueDateTime": at("2026-12-07T00:00:00", CST), "recurrence": None}),
    ]
    for target, body in unseen:
        assert error_of(await api.patch(target, json=body)) == (501, "NotImplemented"), body
    posted = await api.post(plain_url.rsplit("/", 1)[0], json={"title": "t", "recurrence": None})
    assert error_of(posted) == (501, "NotImplemented")
    assert (await api.get(plain_url)).json() == plain
    assert (await api.get(url)).json() == repeating


# --- completing, and copying a task that was read ----------------------------------------


async def test_completing_keeps_the_form_of_the_due_date_and_the_copy_keeps_the_rule(fake, api):
    """Seen on D at 11:00 in China: the task moves to D+1, the copy is stamped local midnight."""
    _, _, url = await create(fake, api, dueDateTime=DUE, recurrence=recurring("daily", D, CST))
    fake.now = datetime(2026, 12, 4, 3, 0, tzinfo=UTC)

    answer, read = await patch(api, url, status="completed")
    assert (answer["id"], answer["status"]) == (read["id"], "notStarted")
    assert "completedDateTime" not in answer
    assert answer["dueDateTime"] == shown("2026-12-05")
    assert read["dueDateTime"] == utc("2026-12-04T16:00:00.0000000")
    assert read["recurrence"] == kept("daily", D)  # the start stays where it was

    listed = (await api.get(url.rsplit("/", 1)[0])).json()["value"]
    (copy,) = [task for task in listed if task["id"] != read["id"]]
    assert copy["status"] == "completed"
    assert copy["dueDateTime"] == READ
    assert copy["completedDateTime"] == READ  # midnight of D in China, not of the UTC date
    assert copy["recurrence"] == kept("daily", D)


async def test_a_task_that_a_rule_put_a_day_late_is_completed_from_where_it_is(fake, api):
    """The first run: written without a zone, so due D+1; completed on D it moved to D+2."""
    rule = recurring("daily", D)
    _, _, url = await create(fake, api, dueDateTime=DUE, recurrence=rule)
    fake.now = datetime(2026, 12, 4, 3, 0, tzinfo=UTC)
    answer, read = await patch(api, url, status="completed")
    assert answer["dueDateTime"] == shown("2026-12-06")
    assert read["dueDateTime"] == utc("2026-12-05T16:00:00.0000000")
    listed = (await api.get(url.rsplit("/", 1)[0])).json()["value"]
    (copy,) = [task for task in listed if task["id"] != read["id"]]
    assert copy["dueDateTime"] == utc("2026-12-04T16:00:00.0000000")  # the day it was due
    assert copy["completedDateTime"] == utc("2026-12-03T16:00:00.0000000")  # the day it was done


async def test_a_task_whose_due_date_is_in_utc_form_is_completed_in_that_form(fake, api):
    _, _, url = await create(fake, api, recurrence=recurring("daily", D, CST))
    fake.now = datetime(2026, 12, 4, 3, 0, tzinfo=UTC)
    answer, read = await patch(api, url, status="completed")
    assert answer["dueDateTime"] == read["dueDateTime"] == utc("2026-12-05T00:00:00.0000000")


@pytest.mark.parametrize(("kind", "interval", "named"), [RULES[0], RULES[3]])
async def test_a_copy_made_from_a_task_as_read_comes_out_as_asked(fake, api, kind, interval, named):
    """The request that was seen to work: the returned range with its start and zone replaced."""
    rule = recurring(kind, D, CST, interval=interval, **named)
    _, read, url = await create(fake, api, dueDateTime=DUE, recurrence=rule)
    span = read["recurrence"]["range"] | {"startDate": D, "recurrenceTimeZone": CST}
    body = {"title": "copy", "dueDateTime": DUE}
    body["recurrence"] = {"pattern": read["recurrence"]["pattern"], "range": span}
    copied = await api.post(url.rsplit("/", 1)[0], json=body)
    assert copied.status_code == 201, copied.text
    assert copied.json()["dueDateTime"] == shown(D)
    again = (await api.get(f"{url.rsplit('/', 1)[0]}/{copied.json()['id']}")).json()
    assert (again["dueDateTime"], again["recurrence"]) == (READ, read["recurrence"])


async def test_a_recurrence_sent_back_just_as_it_was_read_starts_at_midnight_utc_again(fake, api):
    """The first run: the range as a GET shows it names UTC, so the copy is a day later still."""
    _, read, url = await create(fake, api, dueDateTime=DUE, recurrence=recurring("daily", D))
    assert read["recurrence"] == kept("daily", "2026-12-05")
    body = {"title": "copy", "dueDateTime": DUE, "recurrence": read["recurrence"]}
    copied = await api.post(url.rsplit("/", 1)[0], json=body)
    assert copied.status_code == 201, copied.text
    assert copied.json()["dueDateTime"] == shown("2026-12-06")
    assert copied.json()["recurrence"] == kept("daily", "2026-12-06", CST)
