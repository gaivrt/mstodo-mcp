"""Experiment B: paging and throttling. Experiment C, which reads B's tasks, is probe_exp_query."""

import asyncio
import itertools
from collections import Counter

from probe_http import Session
from probe_report import GRAPH, Reply, address, compact, yes


def order(values: list) -> str:
    """Whether a sequence of strings runs ascending, descending, neither, or is all equal."""
    if len(values) < 2 or not all(isinstance(value, str) for value in values):
        return "cannot be judged"
    pairs = list(itertools.pairwise(values))
    up, down = all(a <= b for a, b in pairs), all(a >= b for a, b in pairs)
    return "all equal" if up and down else "ascending" if up else "descending" if down else "mixed"


def _link(reply: Reply) -> str:
    return "present" if reply.get("@odata.nextLink") else "absent"


async def paging(s: Session) -> None:
    throttled = len(s.throttled)
    with s.step("(1) create 12 tasks, 4 requests in flight at a time"):
        replies: list[Reply] = []
        for batch in itertools.batched(range(1, 13), 4):
            posts = [s.request("POST", s.tasks, json={"title": f"page {n:02d}"}) for n in batch]
            for result in await asyncio.gather(*posts, return_exceptions=True):
                if isinstance(result, BaseException):
                    raise result
                replies.append(result)
        statuses = compact(dict(Counter(reply.status for reply in replies)))
        s.say(f'POST {address(s.tasks, None, s.aliases)} x12, body {{"title":"page NN"}}')
        s.say(f"  -> statuses {statuses}")
        during = len(s.throttled) - throttled
        s.conclude(f"12 creations, 4 in flight: statuses {statuses}; throttled responses: {during}")

    with s.step("(2) GET the tasks without parameters, then follow @odata.nextLink to the end"):
        listing = await s.pages(s.tasks)
        first = listing.replies[0]
        s.say(f"GET {address(s.tasks, None, s.aliases)}")
        s.say(first.line(listing=True))
        link = first.get("@odata.nextLink")
        prefix = ""
        if isinstance(link, str):
            s.say(f"  nextLink: {address(link, None, s.aliases)}")
            prefix = f" (starts with {GRAPH}/: {yes(link.startswith(f'{GRAPH}/'))})"
        titles = [str(task.get("title")) for task in listing.items]
        pages = f"{len(titles)} task(s) on {len(listing.replies)} page(s)"
        s.say(f"  followed to the end: statuses {listing.statuses}, {pages}")
        if listing.problem:
            s.say(f"  STOPPED EARLY: {listing.problem}")
        s.say(f"  order of the titles: {', '.join(titles)}")
        by_time = order([task.get("createdDateTime") for task in listing.items])
        s.conclude(
            f"no parameters: {len(first.items)} items on the first page, nextLink {_link(first)}"
            f"{prefix}; in total {pages}; order by title: {order(titles)}, "
            f"by createdDateTime: {by_time}"
        )

    for number, top in enumerate(("5", "100", "1000"), start=3):
        with s.step(f"({number}) $top={top}"):
            reply = await s.call("GET", s.tasks, params={"$top": top}, listing=True)
            size = f"{reply.status}, {len(reply.items)} items on the first page"
            s.conclude(f"$top={top}: " + reply.then(f"{size}, nextLink {_link(reply)}"))
