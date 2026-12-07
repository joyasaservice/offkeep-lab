"""Expected values of the `analytics` experiment, computed from the ground truth of the traffic.

Pure functions over ground-truth.json's request records (see traffic.py). Where a metric has a
tool-independent meaning ("pages opened") the rule says so; where a metric only exists as one
tool's definition (Offspot's "minutes of activity"), the rule applies that tool's documented
definition to what was sent, so the comparison checks the implementation against its own rule.
"""

from __future__ import annotations

import datetime
import re
import urllib.parse
from collections import Counter, defaultdict
from collections.abc import Iterable
from typing import Any

CONTENT = re.compile(r"^/content/(?P<zim>[^/?]+)(?P<rest>/[^?]*)?")
VISIT_GAP_S = 30 * 60
# Page navigations that return an HTML page: what a publisher means by "pages opened".
PAGE_KINDS = frozenset({"article", "home-target", "alias-target", "search"})

Request = dict[str, Any]


def day(r: Request) -> str:
    return str(r["time"])[:10]


def zim_of(path: str) -> str | None:
    match = CONTENT.match(path)
    return match.group("zim") if match else None


def decoded(path: str) -> str:
    return urllib.parse.unquote(path)


def home_visits(requests: Iterable[Request]) -> Counter[tuple[str, str]]:
    """Requests for a ZIM's home URL (/content/<zim>/), per (day, zim). Offspot's definition
    (a request for /content/<zim> or /content/<zim>/), which is also what a reader does."""
    return Counter((day(r), str(zim_of(r["path"]))) for r in requests if r["kind"] == "home")


def pages_opened(requests: Iterable[Request]) -> list[Request]:
    return [r for r in requests if r["kind"] in PAGE_KINDS and r["status"] == 200]


def content_pages_by_zim(requests: Iterable[Request]) -> Counter[tuple[str, str]]:
    """Pages opened inside each ZIM, per (day, zim)."""
    return Counter(
        (day(r), str(zim_of(r["path"]))) for r in pages_opened(requests) if zim_of(r["path"])
    )


def content_pages_by_path(requests: Iterable[Request]) -> Counter[tuple[str, str]]:
    """Pages opened per (day, decoded path), for /content pages only."""
    return Counter(
        (day(r), decoded(r["path"])) for r in pages_opened(requests) if zim_of(r["path"])
    )


def matomo_default_tracked(requests: Iterable[Request]) -> list[Request]:
    """What Matomo's log importer tracks with its default options, by its documented rules:
    successful (2xx/304) requests that are not static files (by extension) or downloads.
    Kiwix's /suggest answers (JSON for the search box) have no extension, so they count."""
    return [
        r
        for r in requests
        if r["status"] in (200, 304) and r["kind"] != "asset" and r["kind"] != "notfound"
    ]


def visits(requests: Iterable[Request]) -> Counter[str]:
    """Visits per day: a device's tracked requests with no gap over 30 minutes."""
    by_device: dict[str, list[Request]] = defaultdict(list)
    for r in requests:
        by_device[r["device"]].append(r)
    counts: Counter[str] = Counter()
    for rs in by_device.values():
        last: float | None = None
        for r in sorted(rs, key=lambda x: x["ts"]):
            if last is None or r["ts"] - last > VISIT_GAP_S:
                counts[day(r)] += 1
            last = r["ts"]
    return counts


def unique_devices(requests: Iterable[Request]) -> Counter[str]:
    seen = {(day(r), r["device"]) for r in requests}
    return Counter(d for d, _ in seen)


def searches(requests: Iterable[Request]) -> Counter[tuple[str, str]]:
    """Searches per (day, keyword), from Kiwix's ?pattern= parameter."""
    counts: Counter[tuple[str, str]] = Counter()
    for r in requests:
        if r["kind"] == "search":
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(str(r["path"])).query)
            counts[(day(r), query["pattern"][0])] += 1
    return counts


def by_day(
    requests: Iterable[Request], kinds: set[str], status: set[int] | None = None
) -> Counter[str]:
    return Counter(
        day(r) for r in requests if r["kind"] in kinds and (status is None or r["status"] in status)
    )


def offspot_slots(timestamps: Iterable[float]) -> int:
    """Offspot's minutes of activity for one hourly period (UsageRecorder in v0.3.1).

    10-minute slots aligned on the period's first request; at most 6 slots; a request 60 or
    more minutes after the first lands in the last slot. Returns minutes (slots x 10).
    """
    starts: set[int] = set()
    first: int | None = None
    for ts in sorted(timestamps):
        minute = int(ts // 60)
        if first is None:
            first = minute
        span = minute - first
        slot = first + 50 if span >= 60 else minute - span % 10
        starts.add(slot)
    return 10 * len(starts)


def offspot_activity(requests: Iterable[Request], zims: Iterable[str]) -> dict[str, Counter[str]]:
    """Minutes of activity per day, per ZIM package and overall ("all"), by Offspot's rule.

    Every request under /content/<zim> is a package request (assets, redirects and errors
    included). Periods are clock hours in UTC, as in the Offspot container.
    """
    wanted = set(zims)
    hours: dict[tuple[str, str], list[float]] = defaultdict(list)
    for r in requests:
        zim = zim_of(r["path"])
        if zim not in wanted:
            continue
        hour = datetime.datetime.fromtimestamp(r["ts"], datetime.UTC).strftime("%Y-%m-%dT%H")
        hours[(zim, hour)].append(r["ts"])
        hours[("all", hour)].append(r["ts"])
    result: dict[str, Counter[str]] = defaultdict(Counter)
    for (package, hour), stamps in hours.items():
        result[package][hour[:10]] += offspot_slots(stamps)
    return result
