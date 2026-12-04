"""The two small modes of the live probe: --inspect (read-only) and --cleanup."""

from collections.abc import Callable

import httpx
from probe_http import PREFIX, Listing, Session
from probe_report import LISTS, pretty

Out = Callable[[str], None]


async def _all_lists(s: Session) -> tuple[list[dict], list[str]]:
    """Every list of the account: the plain listing joined with delta, which may know more."""
    listings = {"/me/todo/lists": await s.pages(LISTS), "delta": await s.pages(f"{LISTS}/delta")}
    found: dict[str, dict] = {}
    for item in [item for listing in listings.values() for item in listing.items]:
        if isinstance(item.get("id"), str) and "@removed" not in item:
            found.setdefault(item["id"], item)
    problems = [f"{name}: {each.problem}" for name, each in listings.items() if each.problem]
    return list(found.values()), problems


async def _tasks(s: Session, list_id: str) -> Listing:
    """All tasks of a list, open and completed; large pages when the service accepts $top."""
    path = f"{LISTS}/{list_id}/tasks"
    listing = await s.pages(path, params={"$top": "100"})
    return listing if listing.replies[0].ok else await s.pages(path)


async def inspect(client: httpx.AsyncClient, title: str, out: Out) -> bool:
    """Print every task whose title equals ``title`` as raw JSON; sends GET requests only."""
    s = Session(client, out, read_only=True)
    wanted, matches, searched, unread = title.strip().casefold(), 0, 0, []
    try:
        lists, problems = await _all_lists(s)
        for item in lists:
            listing = await _tasks(s, item["id"])
            if listing.problem:
                unread.append(listing.problem)
            searched += len(listing.items)
            for task in listing.items:
                if str(task.get("title", "")).strip().casefold() != wanted:
                    continue
                matches += 1
                path = f"{LISTS}/{item['id']}/tasks/{task.get('id')}"
                out(f"== Match {matches}, in the list: {item.get('displayName')} ==")
                single = await s.request("GET", path)
                if not single.ok:
                    out(f"(GET of the task answered {single.outcome}; this is its listed form)")
                out(pretty(single.data if single.ok else task))
                for kind in ("checklistItems", "linkedResources"):
                    children = await s.pages(f"{path}/{kind}")
                    note = f" (incomplete: {children.problem})" if children.problem else ""
                    out(f"{kind}:{note}")
                    out(pretty(children.items))
                out("")
    except httpx.TransportError as exc:
        out(f"Network failure, stopped: {type(exc).__name__}: {exc}")
        return False
    found = f"{matches} task(s) titled {title.strip()!r}"
    out(f"{found}; searched {searched} tasks in {len(lists)} lists.")
    for problem in problems:
        out(f"Warning: the lists could not be read completely ({problem}).")
    if unread:
        out(f"Warning: the tasks of {len(unread)} list(s) could not be read completely: {unread}")
    return bool(lists)


async def cleanup(client: httpx.AsyncClient, out: Out) -> bool:
    """Delete every list whose name starts with the probe prefix; tell which ones."""
    s = Session(client, out)
    try:
        lists, problems = await _all_lists(s)
        leftovers = [
            item
            for item in lists
            if isinstance(item.get("displayName"), str) and item["displayName"].startswith(PREFIX)
        ]
        failed = 0
        for item in leftovers:
            reply = await s.delete_probe_list(item)
            if reply.ok or reply.status == 404:
                out(f"Deleted: {item['displayName']}")
            else:
                failed += 1
                out(f"Could NOT delete: {item['displayName']} ({reply.outcome})")
    except httpx.TransportError as exc:
        out(f"Network failure, stopped: {type(exc).__name__}: {exc}")
        return False
    if not leftovers:
        out(f"No leftover probe lists: no list name starts with {PREFIX!r}.")
    for problem in problems:
        out(f"Warning: the lists could not be read completely ({problem}).")
    return not failed and bool(lists)
