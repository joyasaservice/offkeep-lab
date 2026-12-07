# /// script
# requires-python = ">=3.13"
# dependencies = ["libzim==4.1.0"]
# ///
"""Synthetic traffic of the `analytics` experiment: real HTTP requests through Caddy, and the
ground truth of what was sent.

    uv run --locked --script experiments/analytics/traffic.py send <corpus> <out dir> <first day>
    uv run --locked --script experiments/analytics/traffic.py replay <caddy log> <out dir>

`send` plans a fixed, seeded schedule of sessions over three simulated days starting at
<first day> (UTC, YYYY-MM-DD), then sends every request through Caddy at kiwix.lab:80 as fast as
it can. Synthetic devices use their own loopback source address and user agent. Like a browser,
it follows redirects and loads the stylesheets and scripts of every HTML page. Each request
carries an X-Offkeep-Seq header. It writes ground-truth.json: one record per request with its
simulated time and the response status.

`replay` copies Caddy's genuine log lines into caddy_access_logs_replay.json with each line's `ts`
set to its request's simulated time (found through X-Offkeep-Seq), in time order as Caddy writes
them, so that both analytics tools see the same three days. Nothing else in a line changes.
"""

from __future__ import annotations

import datetime
import http.client
import json
import random
import re
import sys
import urllib.parse
from pathlib import Path
from typing import Any

from libzim.reader import Archive  # type: ignore[import-untyped]

SEED = 20261124
HOST = "kiwix.lab"
ZIM_WEIGHTS = {"corpus_en": 0.5, "corpus_fr": 0.3, "corpus_sw": 0.2}
DAYS = 3
DEVICES = 16
SESSIONS_PER_DAY = (30, 45)
SEQ_HEADER = "X-Offkeep-Seq"
REPLAY_NAME = "caddy_access_logs_replay.json"
SUBRESOURCE = re.compile(
    r"<link\b[^>]*\brel=\"stylesheet\"[^>]*\bhref=\"([^\"]+)\"|<script\b[^>]*\bsrc=\"([^\"]+)\"",
    re.IGNORECASE,
)


def catalogue(corpus: Path) -> dict[str, dict[str, list[str]]]:
    """Article paths and alias (redirect) paths per ZIM, in a stable order."""
    zims: dict[str, dict[str, list[str]]] = {}
    for zim in ZIM_WEIGHTS:
        archive = Archive(str(corpus / f"{zim}.zim"))
        main = archive.main_entry.get_item().path
        articles, aliases = [], []
        for i in range(archive.entry_count):
            entry = archive.get_entry_by_id(i)
            if entry.is_redirect:
                if entry.get_redirect_entry().get_item().mimetype.startswith("text/html"):
                    aliases.append(entry.path)
            elif entry.get_item().mimetype.startswith("text/html") and entry.path != main:
                articles.append(entry.path)
        zims[zim] = {"articles": sorted(articles), "aliases": sorted(aliases)}
    return zims


def devices(rng: random.Random) -> list[dict[str, Any]]:
    """Synthetic devices: a loopback address, a browser user agent and how often it comes."""
    agents = [
        "Mozilla/5.0 (Linux; Android {v}; Tablet) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/1{c}.0.0.0 Safari/537.36",
        "Mozilla/5.0 (X11; Linux x86_64; rv:1{c}.0) Gecko/20100101 Firefox/1{c}.0",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/1{c}.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Linux; Android {v}; Phone) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/1{c}.0.0.0 Mobile Safari/537.36",
    ]
    return [
        {
            "device": f"d{i:02}",
            "ip": f"127.0.0.{11 + i}",
            "user_agent": agents[i % len(agents)].format(v=10 + i, c=30 + i),
            # A few devices come back often, most only now and then (repeat visits).
            "weight": 1.0 / (1 + i) ** 0.8,
            "lang": rng.choices(list(ZIM_WEIGHTS), weights=list(ZIM_WEIGHTS.values()))[0],
        }
        for i in range(DEVICES)
    ]


def plan(zims: dict[str, dict[str, list[str]]], first_day: datetime.date) -> list[dict[str, Any]]:
    """Sessions with their actions and simulated start times. Fixed by SEED."""
    rng = random.Random(SEED)
    devs = devices(rng)
    popularity = {}
    for zim, entries in zims.items():
        ranked = entries["articles"][:]
        rng.shuffle(ranked)  # a few articles far more popular than the rest (Zipf-like)
        popularity[zim] = (ranked, [1.0 / (r + 1) for r in range(len(ranked))])
    sessions: list[dict[str, Any]] = []
    busy_until: dict[str, datetime.datetime] = {}
    for day in range(DAYS):
        date = first_day + datetime.timedelta(days=day)
        starts = sorted(
            datetime.datetime.combine(date, datetime.time(7, tzinfo=datetime.UTC))
            + datetime.timedelta(seconds=rng.randrange(13 * 3600))
            for _ in range(rng.randint(*SESSIONS_PER_DAY))
        )
        for start in starts:
            device = rng.choices(devs, weights=[d["weight"] for d in devs])[0]
            # One device's sessions are at least 45 minutes apart, so that "a visit" (30
            # minutes of inactivity) means the same thing to the ground truth and to Matomo.
            if start < busy_until.get(device["device"], start):
                continue
            zim = device["lang"] if rng.random() < 0.7 else rng.choice(list(ZIM_WEIGHTS))
            ranked, weights = popularity[zim]
            actions: list[dict[str, str]] = []
            if rng.random() < 0.6:
                actions.append({"kind": "home", "path": f"/content/{zim}/"})
            body = [
                {"kind": "article", "path": f"/content/{zim}/{quote(p)}"}
                for p in rng.choices(ranked, weights=weights, k=rng.randint(1, 6))
            ]
            if rng.random() < 0.25:
                word = rng.choice(ranked).split("_")[0][:12] or "acid"
                body += [
                    {"kind": "suggest", "path": f"/suggest?{qs(content=zim, term=word[:n])}"}
                    for n in (2, 3, 4)
                    if n <= len(word)
                ]
                body.append(
                    {"kind": "search", "path": f"/search?{qs(pattern=word, **{'books.name': zim})}"}
                )
            if rng.random() < 0.15 and zims[zim]["aliases"]:
                alias = rng.choice(zims[zim]["aliases"])
                body.append({"kind": "alias", "path": f"/content/{zim}/{quote(alias)}"})
            if rng.random() < 0.1:
                body.append(
                    {"kind": "notfound", "path": f"/content/{zim}/Missing_{rng.randrange(10**6)}"}
                )
            actions += body
            offsets, t = [], 0
            for _ in actions:
                offsets.append(t)
                t += rng.randint(15, 180)
            sessions.append(
                {
                    "device": device,
                    "zim": zim,
                    "start": start,
                    "actions": actions,
                    "offsets": offsets,
                }
            )
            busy_until[device["device"]] = start + datetime.timedelta(seconds=t + 45 * 60)
    return sorted(sessions, key=lambda s: s["start"])


def quote(path: str) -> str:
    return urllib.parse.quote(path, safe="/:,()'!*-._~")


def qs(**params: str) -> str:
    return urllib.parse.urlencode(params)


class Sender:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def get(
        self,
        device: dict[str, Any],
        path: str,
        when: datetime.datetime,
        kind: str,
        referer: str | None,
    ) -> tuple[int, str, str, str | None]:
        seq = len(self.records)
        conn = http.client.HTTPConnection(
            "127.0.0.1", 80, timeout=30, source_address=(device["ip"], 0)
        )
        headers = {
            "Host": HOST,
            "User-Agent": device["user_agent"],
            SEQ_HEADER: str(seq),
            "Accept-Language": "en",
        }
        if referer:
            headers["Referer"] = referer
        conn.request("GET", path, headers=headers)
        response = conn.getresponse()
        body = response.read()
        conn.close()
        content_type = response.getheader("Content-Type", "") or ""
        self.records.append(
            {
                "seq": seq,
                "ts": when.timestamp(),
                "time": when.isoformat(),
                "device": device["device"],
                "ip": device["ip"],
                "kind": kind,
                "path": path,
                "status": response.status,
                "content_type": content_type.split(";")[0],
            }
        )
        location = response.getheader("Location")
        text = body.decode("utf-8", "replace") if content_type.startswith("text/html") else ""
        return response.status, content_type, text, location

    def page(
        self,
        device: dict[str, Any],
        path: str,
        when: datetime.datetime,
        kind: str,
        referer: str | None,
    ) -> None:
        """A browser navigation: follow redirects, then load the page's stylesheets and scripts."""
        status, _, text, location = self.get(device, path, when, kind, referer)
        hops = 0
        while status in (301, 302, 303, 307, 308) and location and hops < 5:
            hops += 1
            target = urllib.parse.urlsplit(urllib.parse.urljoin(f"http://{HOST}{path}", location))
            path = target.path + (f"?{target.query}" if target.query else "")
            when += datetime.timedelta(milliseconds=50)
            status, _, text, location = self.get(device, path, when, f"{kind}-target", referer)
        if status != 200 or not text:
            return
        page_url = f"http://{HOST}{path}"
        for i, match in enumerate(SUBRESOURCE.finditer(text)):
            ref = match.group(1) or match.group(2)
            url = urllib.parse.urlsplit(urllib.parse.urljoin(page_url, ref))
            if url.scheme not in ("http", "") or (url.netloc and url.netloc != HOST):
                continue
            sub = url.path + (f"?{url.query}" if url.query else "")
            self.get(
                device, sub, when + datetime.timedelta(milliseconds=100 + 10 * i), "asset", page_url
            )


def send(corpus: Path, out: Path, first_day: datetime.date) -> None:
    zims = catalogue(corpus)
    sessions = plan(zims, first_day)
    sender = Sender()
    for session in sessions:
        referer = None
        for action, offset in zip(session["actions"], session["offsets"], strict=True):
            when = session["start"] + datetime.timedelta(seconds=offset)
            if action["kind"] == "suggest":  # an XHR from the search box, not a page
                sender.get(session["device"], action["path"], when, "suggest", referer)
                continue
            sender.page(session["device"], action["path"], when, action["kind"], referer)
            referer = f"http://{HOST}{action['path']}"
    out.mkdir(parents=True, exist_ok=True)
    ground_truth = {
        "seed": SEED,
        "first_day": first_day.isoformat(),
        "days": DAYS,
        "host": HOST,
        "devices": devices(random.Random(SEED)),
        "sessions": [
            {
                "device": s["device"]["device"],
                "zim": s["zim"],
                "start": s["start"].isoformat(),
                "actions": len(s["actions"]),
            }
            for s in sessions
        ],
        "requests": sender.records,
    }
    (out / "ground-truth.json").write_text(json.dumps(ground_truth, indent=1), "utf-8")
    print(f"{len(sessions)} sessions, {len(sender.records)} requests", flush=True)


def replay(caddy_log: Path, out: Path) -> None:
    truth = json.loads((out / "ground-truth.json").read_text("utf-8"))
    ts = {r["seq"]: r["ts"] for r in truth["requests"]}
    lines: dict[int, str] = {}
    other = 0
    for line in caddy_log.read_text("utf-8").splitlines():
        entry = json.loads(line)
        seq = entry.get("request", {}).get("headers", {}).get(SEQ_HEADER, [None])[0]
        if seq is None or int(seq) not in ts:
            other += 1
            continue
        entry["ts"] = ts[int(seq)]
        lines[int(seq)] = json.dumps(entry, separators=(",", ":"))
    missing = sorted(set(ts) - set(lines))
    if missing:
        raise SystemExit(f"{len(missing)} requests have no Caddy log line, e.g. {missing[:5]}")
    # In time order, as Caddy writes them. Sessions overlap, so send order is not time order.
    order = sorted(lines, key=lambda s: (ts[s], s))
    (out / REPLAY_NAME).write_text("".join(lines[s] + "\n" for s in order), "utf-8")
    print(f"{len(lines)} log lines replayed, {other} other lines left out", flush=True)


def main() -> None:
    match sys.argv[1:]:
        case ["send", corpus, out, first_day]:
            send(Path(corpus), Path(out), datetime.date.fromisoformat(first_day))
        case ["replay", caddy_log, out]:
            replay(Path(caddy_log), Path(out))
        case _:
            raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
