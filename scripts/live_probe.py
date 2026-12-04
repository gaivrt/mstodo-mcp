"""Live probe: a fixed set of experiments against the real Microsoft To Do service.

    uv run python scripts/live_probe.py                    run all experiments, print the report
    uv run python scripts/live_probe.py --inspect "TITLE"  read-only: tasks with that title as JSON
    uv run python scripts/live_probe.py --cleanup          delete probe lists a crashed run left
    uv run python scripts/live_probe.py --follow-up        run only the follow-up on repeating tasks

Every write goes to one temporary list named "mstodo-mcp probe <date time>", which is deleted
at the end. The report of the automatic mode contains no list names, task titles or account
names, so it can be pasted into a chat as it is.
"""

import argparse
import asyncio
import functools
import sys
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx
from probe_exp_content import inline_children, note_body, other_fields, steps
from probe_exp_dates import due_dates, reminders
from probe_exp_done import completion_date
from probe_exp_lifecycle import attachments, recurrence, stale_ids
from probe_exp_lists import list_enumeration, the_list_itself
from probe_exp_paging import paging
from probe_exp_query import query_options
from probe_exp_repeat import follow_up
from probe_http import PREFIX, Session, failure
from probe_modes import cleanup, inspect
from probe_report import GRAPH, LISTS, header, scrub

from mstodo_mcp.auth import Auth, AuthError
from mstodo_mcp.config import load_config
from mstodo_mcp.dates import user_zone

Experiment = Callable[[Session], Awaitable[None]]
EXPERIMENTS: list[tuple[str, str, Experiment]] = [
    ("A", "List enumeration", list_enumeration),
    ("B", "Paging and throttling", paging),
    ("C", "Query options", query_options),
    ("D", "Due dates", due_dates),
    ("E", "Reminders", reminders),
    ("F", "Note body", note_body),
    ("G", "Children inline on create", inline_children),
    ("H", "Steps", steps),
    ("I", "Recurrence", recurrence),
    ("J", "Completion date", completion_date),
    ("K", "Other fields", other_fields),
    ("L", "Stale ids", stale_ids),
    ("M", "Attachments surface", attachments),
    ("N", "The list itself", the_list_itself),
]
HOW_TO_REMOVE = "Remove it in the To Do app, or run: uv run python scripts/live_probe.py --cleanup"


class Stop(Exception):
    """The run cannot go on (there is no temp list to work in)."""


async def _create_temp_list(s: Session) -> None:
    name = f"{PREFIX}{s.now.astimezone(s.zone):%Y-%m-%d %H:%M:%S}"
    s.say("")
    s.say("== Setup: the temporary list ==")
    try:
        reply = await s.call("POST", LISTS, json={"displayName": name}, dump=True)
    except BaseException:  # a network failure or Ctrl+C: the service may have got the request
        s.say(f'The creating request did not finish. Should a list named "{name}" exist anyway:')
        s.say(HOW_TO_REMOVE)
        raise
    if s.throttled:
        s.say(f'The creating request was retried. Should two lists named "{name}" exist:')
        s.say(HOW_TO_REMOVE)
    if not reply.id:
        raise Stop(f"the temporary list could not be created ({reply.outcome})")
    s.temp_id, s.temp_name = reply.id, name


async def _delete_temp_list(s: Session, full: bool) -> None:
    """Delete the temp list and look whether it is gone; a failing request is only reported."""
    if not s.temp_id:
        return
    s.letter = "N"  # in the full run this belongs to experiment N; the follow-up has none
    s.say("")
    s.say(f"== Cleanup: deleting the temporary list{' (last part of N)' if full else ''} ==")
    try:
        reply = await s.call("DELETE", s.temp_path)
        s.deleted = reply.ok or reply.status == 404
        after = await s.call("GET", s.temp_path, show=("displayName",))
        s.deleted = s.deleted or after.status == 404
        s.conclude(
            f"DELETE of a list that still contains tasks: {reply.outcome}; "
            f"GET of the list afterwards: {after.outcome}"
        )
    except Exception as exc:
        s.say(f"  !! {failure(exc)}")


def _summary(s: Session, completed: bool, experiments: list[tuple[str, str, Experiment]]) -> None:
    s.say("")
    s.say("== Summary ==")
    for letter, title, _ in experiments:
        s.say(f"{letter}. {title}")
        lines = [text for owner, text in s.conclusions if owner == letter]
        for text in lines or ["(no conclusion: not run, or nothing mechanical to conclude)"]:
            s.say(f"  => {text}")
    waits = ", ".join(str(value) if value is not None else "absent" for _, value in s.throttled)
    statuses = ", ".join(str(status) for status, _ in s.throttled)
    s.say(f"Throttled responses (429/503/504): {len(s.throttled)}")
    if s.throttled:
        s.say(f"  statuses: {statuses}; Retry-After values: {waits}")
    s.say(f"Requests sent: {s.sent}")
    s.say(f"Run completed: {'yes' if completed else 'NO, it was aborted'}")
    if s.deleted:
        s.say("Temporary list deleted: yes")
    elif s.temp_id:
        s.say(f'Temporary list deleted: NO. It is named "{s.temp_name}".')
        s.say(HOW_TO_REMOVE)
    else:
        s.say("Temporary list deleted: nothing to delete (its creation did not succeed)")


async def run_probe(
    client: httpx.AsyncClient,
    zone: ZoneInfo,
    now: datetime,
    out: Callable[[str], None],
    *,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    experiments: list[tuple[str, str, Experiment]] | None = None,
) -> bool:
    """Run every experiment inside a fresh temp list; return whether the run completed.

    ``out`` receives the report line by line. The temp list is deleted whatever happens.
    ``experiments`` replaces the full set: the follow-up run passes its own parts.
    """
    chosen = EXPERIMENTS if experiments is None else experiments
    s = Session(client, lambda text: out(scrub(text)), zone, now, sleep)
    for line in header(now, zone, s.windows_zone):
        s.say(line)
    completed = False
    try:
        try:
            await _create_temp_list(s)
            for letter, title, experiment in chosen:
                s.letter = letter
                s.say("")
                s.say(f"== {letter}. {title} ==")
                try:
                    await experiment(s)
                except httpx.TransportError:
                    raise
                except Exception as exc:  # one experiment going wrong must not stop the others
                    s.conclude(f"the experiment stopped early: {failure(exc)}")
            completed = True
        except httpx.TransportError as exc:
            s.say("")
            s.say(f"ABORTED: network failure: {type(exc).__name__}: {exc}")
        except Stop as stop:
            s.say("")
            s.say(f"ABORTED: {stop}")
        finally:
            await _delete_temp_list(s, experiments is None)
    finally:
        _summary(s, completed, chosen)
    return completed


def make_client(token: str) -> httpx.AsyncClient:
    """The HTTP client for the real service. No retries or redirects are hidden in it."""
    headers = {"Authorization": f"Bearer {token}"}
    return httpx.AsyncClient(base_url=GRAPH, timeout=30, headers=headers)


async def _run(args: argparse.Namespace, token: str, zone: ZoneInfo) -> bool:
    out = functools.partial(print, flush=True)
    async with make_client(token) as client:
        if args.inspect is not None:
            return await inspect(client, args.inspect, out)
        if args.cleanup:
            return await cleanup(client, out)
        experiments = follow_up() if args.follow_up else None
        return await run_probe(client, zone, datetime.now(UTC), out, experiments=experiments)


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="live_probe.py",
        description="Probe the real Microsoft To Do service once and print a report. Without "
        "options: run all experiments inside a temporary list, which is deleted at the end.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--inspect",
        metavar="TITLE",
        help="read-only: print every task with this title (any list, open or completed) as "
        "raw JSON, with its checklistItems and linkedResources",
    )
    mode.add_argument(
        "--cleanup",
        action="store_true",
        help=f'delete the lists whose name starts with "{PREFIX}" (left by a crashed run)',
    )
    # Not in --help: the follow-up is one extra experiment, described at the top of this file.
    mode.add_argument("--follow-up", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _arguments(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        config = load_config()
        zone = user_zone(config.timezone)
    except ValueError as exc:
        print(exc)
        return 1
    if config.read_only and args.inspect is None:
        print(
            "Refused: MSTODO_READ_ONLY is set, so the access token has no write permission. "
            "The probe and --cleanup need to write; unset it for this run. "
            "(--inspect works read-only.)"
        )
        return 1
    try:
        # A fresh token: the run takes minutes and a 401 halfway would spoil it.
        token = Auth(config).token(force_refresh=True)
    except AuthError as exc:
        print(exc)
        return 1
    try:
        return 0 if asyncio.run(_run(args, token, zone)) else 1
    except KeyboardInterrupt:
        print("Interrupted. Should a probe list be left over:")
        print(HOW_TO_REMOVE)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
