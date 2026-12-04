"""The follow-up run (--follow-up): which request makes a repeating task due on the asked date.

Part 1 creates every rule the product writes in every request shape, part 6 the daily rule in
a zone west of UTC. Parts 2 and 3 are in probe_exp_repeat_changes, parts 4 and 5 in
probe_exp_repeat_steps; the rules, the shapes and the wording of dates in probe_exp_repeat_rules.
"""

import functools
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time, tzinfo
from zoneinfo import ZoneInfo

from probe_exp_repeat_changes import copying, patching
from probe_exp_repeat_rules import (
    DAILY,
    SHAPES,
    SHOWN,
    WEST,
    Found,
    about,
    lateness,
    rules,
    shapes,
    span,
    state,
)
from probe_exp_repeat_steps import expanding, inline_steps
from probe_http import Session
from probe_report import Reply

Experiment = Callable[[Session], Awaitable[None]]
FAILED = "no verdict (the probe failed at this case)"


async def case(
    s: Session, title: str, due: dict | None, rule: dict, asked: date, zone: tzinfo | None = None
) -> tuple[str, Reply]:
    """POST one repeating task, GET it, word both answers; returns the verdict and the POST.

    The verdict is the one of the GET, which shows what the service keeps. The calendar dates
    are judged in ``zone``, the user's unless given.
    """
    body = {"title": title} | ({"dueDateTime": due} if due else {}) | {"recurrence": rule}
    created = await s.create(body, SHOWN)
    if not created.id:
        return created.then("no id came back"), created
    read = await s.call("GET", s.task(created), show=SHOWN)
    for name, answer in (("POST", created), ("GET", read)):
        if answer.ok:
            s.say(f"  = {name}: {state(asked, answer, s, zone)}")
    posted = lateness(asked, created.get("dueDateTime"), s, zone)
    if not read.ok:
        return f"{posted} (by the POST answer: the GET was rejected, {read.outcome})", created
    verdict = lateness(asked, read.get("dueDateTime"), s, zone)
    return (verdict if verdict == posted else f"{verdict} (the POST answered: {posted})"), created


async def creating(s: Session, found: Found) -> None:
    d = s.today
    s.say(
        f"D = {d} ({d:%A}). User zone: {s.windows_zone} (Windows name), {s.zone.key} (IANA name)."
    )
    s.say("Every case: POST the task, then GET it. A line that starts with '=' words one answer:")
    s.say("its due date as a calendar date in the user's zone next to D, and the range it holds.")
    s.conclude(
        f"D = {d:%a} {d} is the due date asked for; a verdict compares it with the due date that "
        "came back, taken as a calendar date in the user's zone"
    )
    legend = "; ".join(f"{letter} = {text}" for letter, text in SHAPES.items())
    s.conclude(f"request shapes (d, e and f for the daily rule only): {legend}")
    exact, lines = dict.fromkeys(SHAPES, 0), []
    for name, pattern in rules(d).items():
        told = []
        for letter, (due, span_) in shapes(s).items():
            if letter not in ("abcdef" if name == "daily" else "abc"):
                continue
            verdict = FAILED
            with s.step(f"({name}, {letter}) {SHAPES[letter]}"):
                rule = {"pattern": pattern, "range": span_}
                verdict, created = await case(s, f"repeat {name} {letter}", due, rule, d)
                found.made[name, letter] = created
                found.b_rejected |= letter == "b" and not created.ok
            told.append(f"{letter} {verdict}")
            exact[letter] += verdict == "as asked"
        lines.append(f"{about(name, pattern)}: " + "; ".join(told))
    for line in lines:
        s.conclude(line)
    counts = ", ".join(f"shape {letter} {exact[letter]}" for letter in "abc")
    s.conclude(f"rules, out of {len(lines)}, due on D at midnight in the user's zone: {counts}")


async def west(s: Session) -> None:
    d, (windows, iana) = s.today, WEST
    zone = ZoneInfo(iana)
    offset = f"UTC{datetime.combine(d, time.min, zone):%z}"
    s.say(f"D = {d} ({d:%A}), written as T00:00:00 in {windows} ({iana}, {offset} on D).")
    s.say("Here a verdict compares D with the returned due date as a calendar date in that zone.")
    told = []
    for letter, span_ in (("a", span(d)), ("b", span(d, windows))):
        verdict = FAILED
        with s.step(f"(west, {letter}) {SHAPES[letter]}; the zone is {windows} throughout"):
            rule = {"pattern": DAILY, "range": span_}
            due = s.at(d, zone=windows)
            verdict, _ = await case(s, f"repeat west {letter}", due, rule, d, zone)
        told.append(f"{letter} {verdict}")
    s.conclude(
        f"daily, written in {windows} ({offset}) and judged as a date in that zone: "
        + "; ".join(told)
    )


def follow_up() -> list[tuple[str, str, Experiment]]:
    """The parts of the follow-up run, in order; they share what the earlier parts found."""
    found = Found()
    share = functools.partial
    return [
        ("1", "Repeating tasks on create: rule by request shape", share(creating, found=found)),
        ("2", "PATCH on existing tasks", share(patching, found=found)),
        ("3", "Copying a repeating task", share(copying, found=found)),
        ("4", "Steps in the creating request", share(inline_steps, found=found)),
        ("5", "$expand on a single task", share(expanding, found=found)),
        ("6", "The daily rule in a zone west of UTC", west),
    ]
