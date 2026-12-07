"""Run the `detect` experiment in the lab VM.

Usage (in the VM, from the checkout):
  uv run --locked python experiments/detect/run.py prepare   # connected: get the official archive
  uv run --locked python experiments/detect/run.py run       # N1: the 4 methods on each archive
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.metadata
import json
import subprocess
import sys
import time
import tomllib
import urllib.request
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import browser as browsing
from playwright.async_api import Browser, async_playwright

from offkeep_lab import evidence, isolation
from offkeep_lab.compose import ComposeProject
from offkeep_lab.detect import (
    Finding,
    Key,
    group_of,
    klass_of,
    parse_zimcheck,
    planted_reference,
    scan_links,
    score,
)
from offkeep_lab.planted import load as load_planted

ROOT = Path(__file__).resolve().parents[2]
EXPERIMENT = ROOT / "experiments" / "detect"
SERVE = ROOT / "lab" / "state" / "apps" / "kiwix" / "serve"
SITE = ROOT / "fixtures" / "planted-site"
KIWIX = ComposeProject(ROOT / "lab" / "apps" / "kiwix")
# An address with no name: the browser needs no name lookup for a local page. With the WAN
# blocked, each lookup of an external name waits a long time, and local lookups wait after them.
KIWIX_HOST, KIWIX_PORT = "127.0.0.1", 8090
KIWIX_URL = f"http://{KIWIX_HOST}:{KIWIX_PORT}"
METHODS = ("validator", "link-scan", "walk", "click-test")
EXAMPLES = 10


def archives() -> dict[str, dict[str, Any]]:
    return tomllib.loads((EXPERIMENT / "archives.toml").read_text(encoding="utf-8"))


def prepare() -> None:
    """Download each archive that has an address, then verify its SHA-256."""
    SERVE.mkdir(parents=True, exist_ok=True)
    for name, spec in archives().items():
        if "url" not in spec:
            continue
        path = SERVE / spec["file"]
        if not path.exists() or evidence.sha256_file(path) != spec["sha256"]:
            urllib.request.urlretrieve(spec["url"], path)
        if evidence.sha256_file(path) != spec["sha256"]:
            raise RuntimeError(f"{name}: the SHA-256 of {path} is not the value in archives.toml")
        print(f"{name}: {path} verified")


def html_entries(path: Path) -> Iterator[tuple[str, str]]:
    """(archive path, text) of each HTML entry that is not a redirect."""
    from libzim.reader import Archive

    for entry in Archive(path).iter_by_path():
        if entry.is_redirect:
            continue
        item = entry.get_item()
        if item.mimetype.startswith("text/html"):
            yield entry.path, bytes(item.content).decode("utf-8", "replace")


async def examine(chromium: Browser, name: str, path: Path, raw: Path) -> dict[str, Any]:
    """Run the 4 methods on one archive. Each browser method starts with a new profile."""
    book_url = f"{KIWIX_URL}/content/{name}/"
    reports: dict[str, set[Finding]] = {}
    seconds: dict[str, float] = {}

    started = time.perf_counter()
    check = subprocess.run(
        ["zimcheck", "--all", "--json", str(path)], capture_output=True, text=True, check=False
    )
    (raw / f"{name}.zimcheck.json").write_text(check.stdout, encoding="utf-8")
    validator, other = parse_zimcheck(json.loads(check.stdout))
    reports["validator"], seconds["validator"] = set(validator), time.perf_counter() - started
    print(f"{name}: validator done", flush=True)

    started = time.perf_counter()
    pages: list[str] = []
    scanned: set[Finding] = set()
    for page, text in html_entries(path):
        pages.append(page)
        scanned.update(scan_links(page, text))
    reports["link-scan"], seconds["link-scan"] = scanned, time.perf_counter() - started
    print(f"{name}: link scan done, {len(pages)} pages", flush=True)

    started = time.perf_counter()
    context = await chromium.new_context()
    walked = await browsing.walk(context, book_url, pages)
    await context.close()
    reports["walk"], seconds["walk"] = walked.findings, time.perf_counter() - started
    print(f"{name}: walk done, {len(walked.links)} link targets", flush=True)

    started = time.perf_counter()
    clicks = await browsing.click_test(chromium, book_url, walked.links)
    # One click tests one target. The result applies to each page that has a link to it.
    reports["click-test"] = {
        Finding(page, row["target"], klass_of(row["target"]))
        for row in clicks
        if row["opens"] is False
        for page in walked.link_pages[row["target"]]
    }
    seconds["click-test"] = time.perf_counter() - started
    print(f"{name}: click test done, {len(clicks)} clicks", flush=True)

    evidence.write_json(raw / f"{name}.walk.json", sorted(walked.evidence, key=str))
    evidence.write_json(raw / f"{name}.clicks.json", clicks)
    evidence.write_json(
        raw / f"{name}.reports.json",
        {method: sorted(finding.key for finding in found) for method, found in reports.items()},
    )
    return {
        "pages": len(pages),
        "reports": reports,
        "seconds": {method: round(value, 1) for method, value in seconds.items()},
        "page_errors": walked.page_errors,
        "clicks": len(clicks),
        "clicks_with_no_result": [row for row in clicks if row["opens"] is None],
        "click_reasons": dict(Counter(str(row["reason"]) for row in clicks).most_common()),
        "clicks_in_second_pass": sum(row["passes"] == 2 for row in clicks),
        "load_reasons": dict(
            Counter(f"{row['kind']}: {row['reason']}" for row in walked.evidence).most_common()
        ),
        "validator_exit": check.returncode,
        "validator_other_lines": dict(Counter(line["check"] for line in other)),
    }


def tables(name: str, data: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """The scores of one archive, and the rows of its list."""
    reports: dict[str, set[Key]] = {
        method: {finding.key for finding in found} for method, found in data["reports"].items()
    }
    cases = planted_reference(load_planted(SITE / "cases.json")) if name == "planted" else {}
    reference: set[Key] = set(cases) if cases else reports["walk"] | reports["click-test"]
    methods: dict[str, Any] = {}
    for method in METHODS:
        result = score(reference, reports[method])
        false_alarms = sorted(reports[method] - reference)
        methods[method] = {
            "found": result.found,
            "missed": result.missed,
            "false_alarms": result.false_alarms,
            "answer": result.answer,
            "seconds": data["seconds"][method],
            "false_alarm_examples": [list(key) for key in false_alarms[:EXAMPLES]],
        }
    rows: list[dict[str, str]] = []
    for page, target in sorted(reference):
        row = {"page": page, "target": target, "class": klass_of(target), "group": group_of(target)}
        if cases:
            row["case"] = cases[(page, target)].id
        for method in METHODS:
            row[method] = "found" if (page, target) in reports[method] else "missed"
        rows.append(row)
    summary = {
        "html_pages": data["pages"],
        "reference": {
            "source": "the planted cases" if cases else "the walk and the click test",
            "items": len(reference),
            "by_class": dict(Counter(row["class"] for row in rows)),
            "by_group": dict(Counter(row["group"] for row in rows)),
        },
        "methods": methods,
        "links_clicked": data["clicks"],
        "clicks_in_second_pass": data["clicks_in_second_pass"],
        "clicks_with_no_result": len(data["clicks_with_no_result"]),
        "click_reasons": data["click_reasons"],
        "load_reasons": data["load_reasons"],
        "pages_with_an_error": len(data["page_errors"]),
        "validator_exit": data["validator_exit"],
        "validator_other_lines": data["validator_other_lines"],
    }
    return summary, rows


def write_tsv(path: Path, rows: list[dict[str, str]]) -> None:
    columns = list(rows[0]) if rows else ["page", "target", "class", "group", *METHODS]
    lines = ["\t".join(columns)]
    lines += ["\t".join(row[column] for column in columns) for row in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def report(run_id: str, check: str, summary: dict[str, Any], rows: dict[str, Any]) -> str:
    lines = [
        f"# detect: run `{run_id}`",
        "",
        f"- Isolation check before and after the run: `{check}`",
        "- Condition: N1. The firewall blocked the WAN, and each browser method had a new profile.",
        "",
    ]
    for name, archive in summary.items():
        reference = archive["reference"]
        lines += [
            f"## `{name}.zim`",
            "",
            f"- HTML pages: {archive['html_pages']}",
            f"- Items that do not open offline: {reference['items']}. "
            f"The source of this list is {reference['source']}.",
            f"- By class: {json.dumps(reference['by_class'], sort_keys=True)}",
            f"- By group: {json.dumps(reference['by_group'], sort_keys=True)}",
            f"- Links that the click test clicked: {archive['links_clicked']}",
            f"- Clicks that needed a second pass: {archive['clicks_in_second_pass']}",
            f"- Clicks with no result after 2 passes: {archive['clicks_with_no_result']}",
            "",
            "| Method | Found | Missed | False alarms | Answer | Seconds |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for method, values in archive["methods"].items():
            lines.append(
                f"| {method} | {values['found']} | {values['missed']} | {values['false_alarms']}"
                f" | `{values['answer']}` | {values['seconds']} |"
            )
        lines.append("")
        if name == "planted":
            lines += [
                "| Case | Class | " + " | ".join(METHODS) + " |",
                "| --- | --- | " + " | ".join("---" for _ in METHODS) + " |",
            ]
            for row in sorted(rows[name], key=lambda row: row["case"]):
                marks = " | ".join(row[method] for method in METHODS)
                lines.append(f"| `{row['case']}` | `{row['class']}` | {marks} |")
            lines.append("")
    return "\n".join(lines)


async def run() -> None:
    run_id = f"detect-{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    raw, results = EXPERIMENT / "runs" / run_id, EXPERIMENT / "results" / run_id
    raw.mkdir(parents=True)
    results.mkdir(parents=True)
    started, since = evidence.utc_now(), f"{datetime.now():%Y-%m-%d %H:%M:%S}"

    subprocess.run(
        [sys.executable, str(SITE / "build.py"), "--out", str(SERVE)],
        check=True,
        capture_output=True,
    )
    # kiwix-serve serves each archive in this folder, so only the archives of `detect` stay in it.
    wanted = {spec["file"] for spec in archives().values()}
    for other in SERVE.glob("*.zim"):
        if other.name not in wanted:
            other.unlink()
    inputs: dict[str, Any] = {}
    for name, spec in archives().items():
        path = SERVE / spec["file"]
        digest = evidence.sha256_file(path)
        if spec.get("sha256", digest) != digest:
            raise RuntimeError(f"{name}: the SHA-256 of {path} is not the value in archives.toml")
        inputs[name] = {
            "file": spec["file"],
            "origin": spec["origin"],
            "bytes": path.stat().st_size,
            "sha256": digest,
        }
    # kiwix-serve reads its archives when it starts.
    KIWIX.restart_cold()

    local = [(KIWIX_HOST, KIWIX_PORT)]
    examined: dict[str, dict[str, Any]] = {}
    checks: dict[str, Any] = {}
    isolation.set_mode(ROOT, "isolate")
    try:
        async with async_playwright() as playwright:
            chromium = await playwright.chromium.launch()

            async def boundary(moment: str) -> None:
                probes = isolation.collect([KIWIX], local)
                probes += await browsing.probe(
                    chromium, f"{KIWIX_URL}/", isolation.BROWSER_EXTERNAL_URL
                )
                verified, problems = isolation.evaluate(probes, "isolate")
                checks[moment] = {"verified": verified, "problems": problems, "probes": probes}

            await boundary("before")
            network = isolation.network_state()
            for name, spec in archives().items():
                examined[name] = await examine(chromium, name, SERVE / spec["file"], raw)
            await boundary("after")
            chromium_version = chromium.version
            await chromium.close()
    finally:
        isolation.set_mode(ROOT, "off")

    blocked = isolation.wan_attempts(since, f"{datetime.now():%Y-%m-%d %H:%M:%S}")
    check = "pass" if all(moment["verified"] for moment in checks.values()) else "fail"
    summary: dict[str, Any] = {}
    rows: dict[str, list[dict[str, str]]] = {}
    for name, data in examined.items():
        summary[name], rows[name] = tables(name, data)
        write_tsv(results / f"{name}.offline.tsv", rows[name])
        evidence.write_json(raw / f"{name}.page-errors.json", data["page_errors"])
        evidence.write_json(raw / f"{name}.clicks-no-result.json", data["clicks_with_no_result"])

    evidence.write_json(
        results / "summary.json",
        {"run_id": run_id, "isolation_check": check, "archives": summary},
    )
    zimcheck = subprocess.run(["zimcheck", "--version"], capture_output=True, text=True)
    evidence.write_json(
        results / "manifest.json",
        {
            "run_id": run_id,
            "started": started,
            "finished": evidence.utc_now(),
            "condition": "N1",
            "git": evidence.git_state(ROOT),
            "machine": evidence.machine_state(),
            "tools": {
                "zimcheck": zimcheck.stdout.strip().splitlines()[:1],
                "libzim": importlib.metadata.version("libzim"),
                "playwright": importlib.metadata.version("playwright"),
                "chromium": chromium_version,
            },
            "images": KIWIX.images(),
            "archives": inputs,
            "browser": {
                "load_timeout_ms": browsing.LOAD_TIMEOUT_MS,
                "click_wait_seconds": browsing.CLICK_WAIT_SECONDS,
                "walk_pages_at_once": browsing.WALK_PAGES_AT_ONCE,
                "clicks_at_once": browsing.CLICKS_AT_ONCE,
            },
            "isolation": checks,
            "network": network,
            "wan_connections_blocked": {
                "count": blocked["count"],
                "destinations": blocked["destinations"],
            },
        },
    )
    (results / "report.md").write_text(report(run_id, check, summary, rows), encoding="utf-8")
    print(f"{results} isolation check: {check}")
    print((results / "report.md").read_text(encoding="utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("prepare", "run"))
    args = parser.parse_args()
    isolation.require_lab_vm()
    if args.step == "prepare":
        prepare()
    else:
        asyncio.run(run())


if __name__ == "__main__":
    main()
