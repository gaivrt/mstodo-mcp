"""Experiments A (list enumeration, read-only on the whole account) and N (the temp list).

A reads the owner's real lists, so it reports counts, flags and lengths only: no name, no id.
"""

import re
from collections import Counter
from urllib.parse import parse_qsl

from probe_http import Listing, Session
from probe_report import GRAPH, LISTS, compact, yes

WELLKNOWN = ("none", "defaultList", "flaggedEmails", "unknownFutureValue")
URL_SAFE = re.compile(r"[A-Za-z0-9_=-]+")


def _ids(items: list[dict]) -> set[str]:
    return {item["id"] for item in items if isinstance(item.get("id"), str)}


def _kind(item: dict) -> str:
    """The wellknownListName, reduced to the documented values so that nothing else leaks."""
    name = item.get("wellknownListName", "<absent>")
    return name if name in (*WELLKNOWN, "<absent>") else "<another value>"


def _query_names(link: str | None) -> list[str]:
    """Names (never values) of the query parameters of a link."""
    query = (link or "").partition("?")[2]
    return sorted({name[:30] for name, _ in parse_qsl(query, keep_blank_values=True)})


def _overview(listing: Listing) -> str:
    text = f"statuses {listing.statuses}, {len(listing.replies)} page(s), "
    text += f"{len(listing.items)} list object(s)"
    return f"{text}; STOPPED EARLY: {listing.problem}" if listing.problem else text


async def list_enumeration(s: Session) -> None:
    s.say("Read-only on the whole account. Reported: counts, flags and id lengths only.")
    plain = await s.pages(LISTS)
    delta = await s.pages(f"{LISTS}/delta")
    s.say(f"GET {LISTS} (following @odata.nextLink): {_overview(plain)}")
    ended = yes(delta.delta_link)
    s.say(f"GET {LISTS}/delta (to the deltaLink): {_overview(delta)}; deltaLink reached: {ended}")

    live = [item for item in delta.items if "@removed" not in item]
    plain_ids, delta_ids = _ids(plain.items), _ids(live)
    only_plain, only_delta = len(plain_ids - delta_ids), len(delta_ids - plain_ids)
    same = plain_ids == delta_ids
    s.say(f"same set of ids in both: {yes(same)}")
    s.say(f"ids only in the plain listing: {only_plain}; ids only in delta: {only_delta}")
    in_plain, in_delta = yes(s.temp_id in plain_ids), yes(s.temp_id in delta_ids)
    s.say(f"the probe's temp list is counted too; in plain: {in_plain}, in delta: {in_delta}")

    lists = list({item["id"]: item for item in [*live, *plain.items] if _ids([item])}.values())
    kinds = dict(Counter(_kind(item) for item in lists))
    shared = sum(item.get("isShared") is True for item in lists)
    foreign = sum(item.get("isOwner") is False for item in lists)
    s.say(f"wellknownListName counts: {compact(kinds)}")
    s.say(f"isShared true: {shared}; isOwner false: {foreign}")
    s.say(f"delta items carrying @removed: {len(delta.items) - len(live)}")
    lengths = sorted({len(item["id"]) for item in lists})
    url_safe = all(URL_SAFE.fullmatch(item["id"]) for item in lists)
    s.say(f"id lengths: {lengths}; ids use only A-Z a-z 0-9 _ - =: {yes(url_safe)}")
    names = sorted({key[:40] for item in lists for key in item})[:20]
    s.say(f"property names on list objects: {compact(names)}")

    links = [*plain.links, *delta.links, *([delta.delta_link] if delta.delta_link else [])]
    inside = all(link.startswith(f"{GRAPH}/") for link in links)
    s.say(f"nextLinks and deltaLinks seen: {len(links)}; all start with {GRAPH}/: {yes(inside)}")
    next_names = compact(_query_names(delta.links[0] if delta.links else None))
    last_names = compact(_query_names(delta.delta_link))
    s.say(f"query parameters of a delta nextLink: {next_names}; of the deltaLink: {last_names}")

    default = next((item for item in lists if item.get("wellknownListName") == "defaultList"), None)
    s.default_list_id = default["id"] if default else None
    counts = f"plain listing: {len(plain_ids)} lists on {len(plain.replies)} page(s); "
    counts += f"delta: {len(delta_ids)} lists on {len(delta.replies)} page(s); "
    counts += f"same ids: {yes(same)}"
    if not same:
        counts += f" (only plain: {only_plain}, only delta: {only_delta})"
    problems = [listing.problem for listing in (plain, delta) if listing.problem]
    s.conclude(counts + (f"; INCOMPLETE: {'; '.join(problems)}" if problems else ""))
    s.conclude(
        f"nextLinks/deltaLinks start with {GRAPH}/: {yes(inside)} ({len(links)} seen); "
        f"delta ends with a deltaLink: {ended}; new temp list visible in delta: {in_delta}"
    )
    s.conclude(
        f"lists: {len(lists)}; wellknownListName {compact(kinds)}; isShared: {shared}; "
        f"isOwner false: {foreign}; id lengths {lengths}; url-safe ids: {yes(url_safe)}"
    )

    top = await s.call("GET", LISTS, params={"$top": "100"}, listing=True)
    s.conclude(f"$top=100 on {LISTS}: " + top.then(f"accepted ({len(top.items)} lists)"))


async def the_list_itself(s: Session) -> None:
    renamed = f"{s.temp_name} renamed"
    with s.step("(1) PATCH displayName: the current name plus ' renamed'"):
        reply = await s.call("PATCH", s.temp_path, json={"displayName": renamed}, dump=True)
        if reply.ok:
            s.temp_name = renamed
        kept = yes(reply.get("displayName") == renamed)
        s.conclude("renaming a list: " + reply.then(f"{reply.status}; name as written: {kept}"))
    with s.step("(2) GET the list"):
        reply = await s.call("GET", s.temp_path, dump=True)
        names = sorted(reply.data) if isinstance(reply.data, dict) else []
        s.conclude("GET a list: " + reply.then(f"{reply.status}; properties: {compact(names)}"))
    s.say("(3) The DELETE of the list, while it still contains tasks, and the GET after it")
    s.say("  happen at the very end; see the cleanup section below.")
