"""Run the `analytics` experiment in the lab VM: the Matomo log import and Offspot Metrics, on
the same synthetic hotspot traffic.

Usage (in the VM, from the checkout, after `lab/vm/guest-prepare.sh kiwix caddy offspot matomo`
and the corpus build):

    uv run --locked python experiments/analytics/run.py

Steps. Each one has the WAN blocked and verified, in the server budget of 4 CPU and 4 GiB:
  T  kiwix-serve behind Caddy: the traffic generator sends three simulated days of requests and
     records the ground truth. traffic.py then copies the Caddy log onto those days.
  A  Offspot Metrics, new: the log goes into its watched folder. Reports for each day,
     processing time, memory, disk, stored personal data, WAN attempts.
  B  Matomo in the lean configuration (lab/apps/matomo): the stock importer with default
     options into site 1, then the archiver. Reports for each day, times, memory, disk.
  C  The importer with its documented options (static files, HTTP errors, redirects, no
     /suggest) into site 2. The site-search parameter of site 2 is `pattern`, as Kiwix uses.
  D  Batch mode: the Matomo stack is stopped at rest. One cycle starts it, imports with the
     documented options into site 3, archives, and stops it.
Then expected.py gives the expected value of each metric from the ground truth.

Memory is working memory: anonymous plus shared memory, for each container. The Matomo importer
runs on the VM host, and its peak is recorded with Matomo.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from offkeep_lab import isolation, resources
from offkeep_lab.compose import ComposeProject
from offkeep_lab.evidence import git_state, machine_state, sha256_file, utc_now, write_json

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "experiments" / "analytics"
CORPUS = ROOT / "lab" / "state" / "fixtures" / "zim-corpus"
STATE = ROOT / "lab" / "state" / "apps"
SERVE = STATE / "kiwix" / "serve"
CADDY_LOG = STATE / "caddy" / "logs" / "caddy_access_logs.json"
OFFSPOT_LOGS = STATE / "offspot" / "logs"
MATOMO_STATE = STATE / "matomo"
APPS = ROOT / "lab" / "apps"
KIWIX, CADDY = ComposeProject(APPS / "kiwix"), ComposeProject(APPS / "caddy")
OFFSPOT, MATOMO = ComposeProject(APPS / "offspot"), ComposeProject(APPS / "matomo")
LOCAL_TARGETS = {
    "kiwix": (("kiwix.lab", 8090),),
    "caddy": (("kiwix.lab", 80),),
    "offspot": (("metrics.lab", 8085),),
    "matomo": (("matomo.lab", 8084),),
}
ZIMS = ("corpus_en", "corpus_fr", "corpus_sw")
PACKAGES = {"Corpus EN": "corpus_en", "Corpus FR": "corpus_fr", "Corpus SW": "corpus_sw"}
OFFSPOT_URL, MATOMO_URL = "http://metrics.lab:8085", "http://matomo.lab:8084"
OFFSPOT_KPIS = {"home_visits": 2001, "activity_minutes": 2003}
CONTAINERS = "offkeep-"
DAYS = 3
REPLAY_NAME = "caddy_access_logs_replay.json"
OPTIONS = [
    "--enable-static",
    "--enable-http-errors",
    "--enable-http-redirects",
    "--exclude-path=/suggest*",
]
# One report at a time, not three: a lower memory peak for Matomo.
ARCHIVE_OPTIONS = ["--concurrent-requests-per-website=1"]
TOOLS = ("offspot", "matomo-default", "matomo-options", "matomo-batch")

_spec = importlib.util.spec_from_file_location("analytics_expected", HERE / "expected.py")
assert _spec and _spec.loader
expected = importlib.util.module_from_spec(_spec)
sys.modules["analytics_expected"] = expected
_spec.loader.exec_module(expected)

CHECKS: dict[str, dict[str, Any]] = {}


def get_json(url: str, timeout: float = 60) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read())


def isolated_check(out: Path, name: str, projects: list[ComposeProject]) -> None:
    """Verify the isolation for the services of this step. Stop the run if it is not verified."""
    targets = [target for project in projects for target in LOCAL_TARGETS[project.name]]
    probes = isolation.collect(projects, targets)
    verified, problems = isolation.evaluate(probes, "isolate")
    CHECKS[name] = {"verified": verified, "problems": problems}
    write_json(out / f"isolation-{name}.json", CHECKS[name] | {"probes": probes})
    if not verified:
        raise SystemExit(f"isolation not verified ({name}): {problems}")


def wan(since: datetime) -> dict[str, Any]:
    now = datetime.now(UTC)
    return isolation.wan_attempts(f"{since:%Y-%m-%d %H:%M:%S} UTC", f"{now:%Y-%m-%d %H:%M:%S} UTC")


def idle_sample(path: Path, seconds: int = 60) -> dict[str, Any]:
    with resources.Sampler(path, 1.0):
        time.sleep(seconds)
    return resources.summarise(path, os.cpu_count() or 1)


def du(project: ComposeProject, service: str, path: str) -> int:
    return int(project.exec(service, "du", "-sb", path).stdout.split()[0])


def image_bytes(projects: list[ComposeProject]) -> dict[str, dict[str, int]]:
    """Unpacked size of each project's images: the software each tool installs."""
    sizes: dict[str, dict[str, int]] = {}
    for project in projects:
        for image in project.images():
            size = subprocess.run(
                ["docker", "image", "inspect", "-f", "{{.Size}}", image["image"]],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            sizes.setdefault(project.name, {})[image["image"]] = int(size)
    return sizes


# --- T: traffic ------------------------------------------------------------------------------


def traffic(out: Path, first_day: date) -> dict[str, Any]:
    SERVE.mkdir(parents=True, exist_ok=True)
    # kiwix-serve serves each archive in this folder, so only the corpus stays in it.
    for other in SERVE.glob("*.zim"):
        other.unlink()
    for zim in ZIMS:
        shutil.copy2(CORPUS / f"{zim}.zim", SERVE / f"{zim}.zim")
    KIWIX.run("up", "--detach", "--wait", "--force-recreate")
    CADDY.run("up", "--detach", "--wait", "--force-recreate")
    CADDY.exec("caddy", "sh", "-c", ": > /logs/caddy_access_logs.json")
    script = ["uv", "run", "--locked", "--script", str(HERE / "traffic.py")]
    started = time.monotonic()
    sent = subprocess.run(
        [*script, "send", str(CORPUS), str(out), first_day.isoformat()],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    )
    send_s = round(time.monotonic() - started, 2)
    time.sleep(2)  # let Caddy flush its last lines
    replayed = subprocess.run(
        [*script, "replay", str(CADDY_LOG), str(out)],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    )
    shutil.copy2(CADDY_LOG, out / "caddy_access_logs.genuine.json")
    return {"send_seconds": send_s, "send": sent.stdout.strip(), "replay": replayed.stdout.strip()}


# --- A: Offspot Metrics ----------------------------------------------------------------------


def offspot_reports(days: list[str]) -> dict[str, Any]:
    reports: dict[str, Any] = {}
    for name, kpi in OFFSPOT_KPIS.items():
        for d in days:
            try:
                value = get_json(f"{OFFSPOT_URL}/api/v1/kpis/{kpi}/values?agg_kind=D&agg_value={d}")
                reports.setdefault(name, {})[d] = value["value"]
            except urllib.error.HTTPError as exc:
                reports.setdefault(name, {})[d] = {"error": exc.code}
    return reports


def offspot_phase(out: Path, replay: Path, days: list[str]) -> dict[str, Any]:
    OFFSPOT.run("down", "--volumes", "--timeout", "30")
    shutil.rmtree(OFFSPOT_LOGS, ignore_errors=True)
    OFFSPOT_LOGS.mkdir(parents=True)
    # The log is in the watched folder before Offspot starts: its watcher reads existing files at
    # startup (catching up on logs written while it was down). Written in place, as Caddy writes;
    # v0.3.1's watcher does not read a file renamed into the folder.
    shutil.copyfile(replay, OFFSPOT_LOGS / replay.name)
    with (
        resources.Sampler(out / "resources-A-processing.csv", 1.0),
        resources.AnonPeak("offkeep-offspot") as peak,
    ):
        started = time.monotonic()
        OFFSPOT.up()
        isolated_check(out, "A", [KIWIX, CADDY, OFFSPOT])
        # Offspot works in real time: its clock follows each line, then, once nothing arrives
        # for 10 s, moves minute by minute up to now. Wait until every day is reported and
        # nothing changes for three polls.
        history: list[tuple[float, str]] = []
        while time.monotonic() - started < 1200:
            time.sleep(15)
            snapshot = json.dumps(offspot_reports(days), sort_keys=True)
            history.append((time.monotonic() - started, snapshot))
            complete = '"error"' not in snapshot
            if complete and len(history) >= 3 and len({s for _, s in history[-3:]}) == 1:
                break
        settled_s = next(t for t, s in history if s == history[-1][1])
    logs = OFFSPOT.logs()
    return {
        "processing_seconds_until_final": round(settled_s, 1),
        "polls": len(history),
        "reports": json.loads(history[-1][1]),
        "memory_after": resources.container_memory("offkeep-offspot"),
        "anon_peak_bytes": peak.peak,
        "working_peak_bytes": peak.peak_working,
        "resources": resources.summarise(out / "resources-A-processing.csv", os.cpu_count() or 1),
        "disk_data_bytes": du(OFFSPOT, "metrics", "/data"),
        "warnings": logs.count("WARNING:"),
        "logs_tail": logs[-20000:],
    }


def offspot_privacy(out: Path) -> dict[str, Any]:
    """What the database holds: search it for the synthetic devices' addresses and agents."""
    db = out / "offspot-database.db"
    OFFSPOT.run("cp", "metrics:/data/database.db", str(db))
    raw = db.read_bytes()
    truth = json.loads((out / "ground-truth.json").read_text("utf-8"))
    return {
        "database_bytes": len(raw),
        "device_addresses_found": sum(d["ip"].encode() in raw for d in truth["devices"]),
        "user_agents_found": sum(d["user_agent"].encode() in raw for d in truth["devices"]),
        "article_paths_found": sum(
            urllib.parse.unquote(r["path"]).encode() in raw
            for r in truth["requests"][:200]
            if r["kind"] == "article"
        ),
    }


# --- B, C: Matomo ----------------------------------------------------------------------------


def matomo_token() -> str:
    for line in (MATOMO_STATE / "auth.ini").read_text().splitlines():
        if line.startswith("token_auth"):
            return line.split("=", 1)[1].strip()
    raise SystemExit("no token_auth in Matomo's auth.ini; run its prepare.sh")


def matomo_api(method: str, **params: Any) -> Any:
    body = urllib.parse.urlencode(
        {
            "module": "API",
            "format": "json",
            "method": method,
            "token_auth": matomo_token(),
            **params,
        }
    ).encode()
    request = urllib.request.Request(f"{MATOMO_URL}/index.php", data=body, method="POST")
    with urllib.request.urlopen(request, timeout=300) as response:
        return json.loads(response.read())


def console(*args: str) -> subprocess.CompletedProcess[str]:
    """Matomo's console, as the web server's user (root would leave unwritable cache files)."""
    return MATOMO.run(
        "exec", "-T", "-u", "www-data", "matomo", "php", "/var/www/html/console", *args
    )


def sql(query: str) -> str:
    return MATOMO.exec(
        "db", "mariadb", "-umatomo", "-plab-db-test-only", "matomo", "-N", "-B", "-e", query
    ).stdout


def matomo_import(
    out: Path, name: str, replay: Path, site: int, options: list[str]
) -> dict[str, Any]:
    command = [
        sys.executable,
        str(MATOMO_STATE / "import_logs.py"),
        f"--url={MATOMO_URL}",
        f"--auth-config={MATOMO_STATE / 'auth.ini'}",
        f"--idsite={site}",
        "--log-format-name=caddy_json",
        *options,
        str(replay),
    ]
    started = time.monotonic()
    # The importer runs on the host, outside the containers: its own peak comes from wait4.
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    output = process.stdout.read() if process.stdout else ""
    _, status, usage = os.wait4(process.pid, 0)
    import_s = round(time.monotonic() - started, 2)
    (out / f"matomo-import-{name}.txt").write_text(output, "utf-8")
    if status != 0:
        raise SystemExit(f"import_logs.py failed ({name}); see matomo-import-{name}.txt")
    started = time.monotonic()
    archived = console(
        "core:archive", f"--url={MATOMO_URL}", "--force-all-websites", *ARCHIVE_OPTIONS
    )
    archive_s = round(time.monotonic() - started, 2)
    (out / f"matomo-archive-{name}.txt").write_text(archived.stdout + archived.stderr, "utf-8")
    return {
        "options": options,
        "archive_options": ARCHIVE_OPTIONS,
        "import_seconds": import_s,
        "archive_seconds": archive_s,
        "importer_peak_rss_bytes": usage.ru_maxrss * 1024,
    }


def matomo_reports(site: int, days: list[str]) -> dict[str, Any]:
    reports: dict[str, Any] = {}
    for d in days:
        common = {"idSite": site, "period": "day", "date": d}
        reports[d] = {
            "visits_summary": matomo_api("VisitsSummary.get", **common),
            "actions": matomo_api("Actions.get", **common),
            "page_urls": matomo_api("Actions.getPageUrls", flat=1, filter_limit=-1, **common),
            "page_titles": matomo_api("Actions.getPageTitles", flat=1, filter_limit=-1, **common),
            "site_search": matomo_api("Actions.getSiteSearchKeywords", filter_limit=-1, **common),
        }
    return reports


def matomo_phase(
    out: Path, name: str, replay: Path, site: int, options: list[str], days: list[str]
) -> dict[str, Any]:
    time.sleep(20)  # on-demand PHP workers started by the isolation check stop after 10 s idle
    memory_before = resources.container_memory("offkeep-matomo")
    db_before = du(MATOMO, "db", "/var/lib/mysql")
    with (
        resources.Sampler(out / f"resources-{name}-processing.csv", 1.0),
        resources.AnonPeak("offkeep-matomo") as peak,
    ):
        timings = matomo_import(out, name, replay, site, options)
    return {
        **timings,
        "reports": matomo_reports(site, days),
        "memory_before": memory_before,
        "memory_after": resources.container_memory("offkeep-matomo"),
        "anon_peak_bytes": peak.peak,
        "working_peak_bytes": peak.peak_working,
        "resources": resources.summarise(
            out / f"resources-{name}-processing.csv", os.cpu_count() or 1
        ),
        "disk_db_bytes_before": db_before,
        "disk_db_bytes_after": du(MATOMO, "db", "/var/lib/mysql"),
        "disk_html_bytes": du(MATOMO, "matomo", "/var/www/html"),
        "enable_internet_features": console(
            "config:get", "--section=General", "--key=enable_internet_features"
        ).stdout.strip(),
    }


def matomo_ui_assets() -> dict[str, Any]:
    """The login page, and the merged stylesheets and scripts every UI page loads."""
    checks: dict[str, Any] = {}
    for name, query in (
        ("login_page", ""),
        ("stylesheets", "?module=Proxy&action=getCss"),
        ("scripts", "?module=Proxy&action=getCoreJs"),
    ):
        try:
            with urllib.request.urlopen(f"{MATOMO_URL}/index.php{query}", timeout=120) as r:
                checks[name] = {"status": r.status, "bytes": len(r.read())}
        except urllib.error.HTTPError as exc:
            checks[name] = {"status": exc.code, "bytes": 0}
    return checks


def batch_phase(out: Path, replay: Path, days: list[str]) -> dict[str, Any]:
    """Matomo stopped between scheduled imports; one start-import-archive-stop cycle."""
    MATOMO.run("stop", "--timeout", "30")
    at_rest = resources.container_memory("offkeep-matomo")
    with (
        resources.Sampler(out / "resources-D-cycle.csv", 1.0),
        resources.AnonPeak("offkeep-matomo") as peak,
    ):
        started = time.monotonic()
        MATOMO.up()
        start_s = round(time.monotonic() - started, 2)
        timings = matomo_import(out, "D", replay, 3, OPTIONS)
        started = time.monotonic()
        MATOMO.run("stop", "--timeout", "30")
        stop_s = round(time.monotonic() - started, 2)
    return {
        **timings,
        "memory_at_rest": at_rest,
        "start_seconds": start_s,
        "stop_seconds": stop_s,
        "anon_peak_bytes": peak.peak,
        "working_peak_bytes": peak.peak_working,
        "resources": resources.summarise(out / "resources-D-cycle.csv", os.cpu_count() or 1),
    }


def matomo_privacy() -> dict[str, Any]:
    ips = [
        line.split("\t")
        for line in sql(
            "SELECT idsite, INET6_NTOA(location_ip), COUNT(*) FROM matomo_log_visit GROUP BY 1, 2"
        ).splitlines()
    ]
    columns = sql(
        "SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='matomo' "
        "AND TABLE_NAME='matomo_log_visit'"
    ).split()
    return {
        "visits_by_site_and_stored_ip": ips,
        "distinct_visitor_ids_by_site": sql(
            "SELECT idsite, COUNT(DISTINCT idvisitor) FROM matomo_log_visit GROUP BY 1"
        ).split(),
        "visit_columns": columns,
        "ip_anonymisation_bytes": console(
            "config:get", "--section=Tracker", "--key=ip_address_mask_length"
        ).stdout.strip(),
        "privacy_options": sql(
            "SELECT option_name, option_value FROM matomo_option"
            " WHERE option_name LIKE 'PrivacyManager%'"
        ),
    }


# --- Accuracy --------------------------------------------------------------------------------


def check(
    rows: list[dict[str, Any]], tool: str, metric: str, key: str, want: int, got: Any
) -> None:
    got_n = (
        int(got) if isinstance(got, (int, float, str)) and str(got).lstrip("-").isdigit() else got
    )
    rows.append(
        {
            "tool": tool,
            "metric": metric,
            "key": key,
            "expected": want,
            "reported": got_n,
            "match": want == got_n,
        }
    )


def matomo_urls(report: list[dict[str, Any]]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for row in report:
        url = str(row.get("url") or "")
        if url:
            path = urllib.parse.unquote(urllib.parse.urlsplit(url).path)
            query = urllib.parse.urlsplit(url).query
            counts[path + (f"?{query}" if query else "")] += int(row.get("nb_hits", 0))
    return counts


def accuracy(
    truth: dict[str, Any],
    a: dict[str, Any],
    b: dict[str, Any],
    c: dict[str, Any],
    batch: dict[str, Any],
    days: list[str],
) -> list[dict[str, Any]]:
    requests = truth["requests"]
    rows: list[dict[str, Any]] = []

    # Offspot: home visits per package, and minutes of activity by its own rule.
    homes = expected.home_visits(requests)
    activity = expected.offspot_activity(requests, ZIMS)
    for d in days:
        visits = a["reports"]["home_visits"][d]
        reported = {
            PACKAGES.get(i["package"], i["package"]): i["visits"] for i in visits.get("items", [])
        }
        for zim in ZIMS:
            check(
                rows, "offspot", "home visits", f"{d} {zim}", homes[(d, zim)], reported.get(zim, 0)
            )
        check(
            rows,
            "offspot",
            "home visits",
            f"{d} total",
            sum(homes[(d, z)] for z in ZIMS),
            visits.get("totalVisits"),
        )
        minutes = a["reports"]["activity_minutes"][d]
        reported = {
            PACKAGES.get(i["package"], i["package"]): i["minutesActivity"]
            for i in minutes.get("items", [])
        }
        for zim in ZIMS:
            check(
                rows,
                "offspot",
                "minutes of activity",
                f"{d} {zim}",
                activity[zim][d],
                reported.get(zim, 0),
            )
        check(
            rows,
            "offspot",
            "minutes of activity",
            f"{d} all packages",
            activity["all"][d],
            minutes.get("totalMinutesActivity"),
        )

    # Matomo. Site 1 (default options): pages per ZIM and per article, and its own rules.
    # Site 2 (documented options): what those options add. Both: visits, visitors, searches.
    by_zim = expected.content_pages_by_zim(requests)
    by_path = expected.content_pages_by_path(requests)
    opened = expected.pages_opened(requests)
    default_tracked = expected.matomo_default_tracked(requests)
    # Paths that are never pages: redirects, errors, assets.
    not_pages = {
        expected.decoded(r["path"])
        for r in requests
        if r["kind"] in {"home", "alias", "notfound", "asset"}
    }

    def on(rs: list[dict[str, Any]], d: str) -> int:
        return sum(1 for r in rs if expected.day(r) == d)

    def titled(report: dict[str, Any], prefix: str) -> int:
        return sum(
            int(t.get("nb_hits", 0))
            for t in report["page_titles"]
            if str(t.get("label", "")).startswith(prefix)
        )

    for tool, phase in (("matomo-default", b), ("matomo-options", c), ("matomo-batch", batch)):
        for d in days:
            report = phase["reports"][d]
            summary, actions = report["visits_summary"], report["actions"]
            if tool == "matomo-default":
                urls = matomo_urls(report["page_urls"])
                for zim in ZIMS:
                    got = sum(
                        n
                        for p, n in urls.items()
                        if expected.zim_of(p) == zim and p not in not_pages
                    )
                    check(rows, tool, "pages opened per ZIM", f"{d} {zim}", by_zim[(d, zim)], got)
                wrong = sum(1 for (dd, p), n in by_path.items() if dd == d and urls.get(p, 0) != n)
                check(rows, tool, "articles with a wrong page count", d, 0, wrong)
                pageviews = actions.get("nb_pageviews")
                check(rows, tool, "pages opened (all)", d, on(opened, d), pageviews)
                check(
                    rows,
                    tool,
                    "tracked by its own default rules",
                    d,
                    on(default_tracked, d),
                    pageviews,
                )
            else:
                # Its rules with these options: pages (searches become site searches; /suggest
                # is excluded), plus redirects and errors as pages; assets count as downloads.
                pages = [r for r in opened if r["kind"] != "search"]
                redirects = [r for r in requests if r["status"] in (301, 302)]
                errors = [r for r in requests if r["status"] == 404]
                assets = [r for r in requests if r["kind"] == "asset"]
                want = on(pages, d) + on(redirects, d) + on(errors, d)
                check(
                    rows,
                    tool,
                    "tracked by its documented options",
                    d,
                    want,
                    actions.get("nb_pageviews"),
                )
                check(rows, tool, "redirects", d, on(redirects, d), titled(report, "302/"))
                check(rows, tool, "HTTP errors (404)", d, on(errors, d), titled(report, "404/"))
                check(
                    rows,
                    tool,
                    "stylesheets and scripts",
                    d,
                    on(assets, d),
                    actions.get("nb_downloads"),
                )
            check(
                rows,
                tool,
                "visits",
                d,
                expected.visits(default_tracked)[d],
                summary.get("nb_visits"),
            )
            check(
                rows,
                tool,
                "unique visitors",
                d,
                expected.unique_devices(default_tracked)[d],
                summary.get("nb_uniq_visitors"),
            )
            # Site search: only sites 2 and 3 know Kiwix's 'pattern' parameter.
            want = sum(n for (dd, _), n in expected.searches(requests).items() if dd == d)
            check(rows, tool, "searches", d, want, actions.get("nb_searches", 0))
    return rows


def working(memory: dict[str, dict[str, int]], *names: str) -> int:
    """Anonymous plus shared memory of the containers whose name holds one of `names`."""
    return sum(
        values["anon_bytes"] + values["shmem_bytes"]
        for container, values in memory.items()
        if any(name in container for name in names)
    )


def idle_cpu(step: dict[str, Any], *names: str) -> float:
    """Median CPU use at rest, as a part of all CPUs of the VM."""
    scopes = step["idle"]["scopes"]
    return round(
        sum(v["cpu_median"] or 0 for k, v in scopes.items() if any(n in k for n in names)), 4
    )


def cost(results: dict[str, Any]) -> dict[str, Any]:
    """The cost table: memory, CPU, disk and time for each tool."""
    a, b, c, d = (results[step] for step in "ABCD")
    software = {app: sum(images.values()) for app, images in results["software_bytes"].items()}
    matomo_peak = {
        step: sum(results[step]["working_peak_bytes"].values()) for step in ("B", "C", "D")
    }
    return {
        "offspot": {
            "working_memory_at_rest_bytes": working(a["memory_at_rest"], "offspot"),
            "working_memory_peak_bytes": sum(a["working_peak_bytes"].values()),
            "cpu_at_rest_median": idle_cpu(a, "offspot"),
            "data_bytes": a["disk_data_bytes"],
            "software_bytes": software["offspot"],
            "seconds_until_final_report": a["processing_seconds_until_final"],
        },
        "matomo": {
            "working_memory_at_rest_bytes": working(c["memory_at_rest"], "matomo"),
            "working_memory_peak_bytes": max(matomo_peak["B"], matomo_peak["C"]),
            "importer_peak_rss_bytes": max(
                b["importer_peak_rss_bytes"], c["importer_peak_rss_bytes"]
            ),
            "cpu_at_rest_median": idle_cpu(c, "matomo"),
            "data_bytes": c["disk_db_bytes_after"],
            "code_bytes": c["disk_html_bytes"],
            "software_bytes": software["matomo"],
            "import_seconds": {"default": b["import_seconds"], "options": c["import_seconds"]},
            "archive_seconds": {"default": b["archive_seconds"], "options": c["archive_seconds"]},
        },
        "matomo-batch": {
            "working_memory_at_rest_bytes": working(d["memory_at_rest"], "matomo"),
            "working_memory_peak_bytes": matomo_peak["D"],
            "importer_peak_rss_bytes": d["importer_peak_rss_bytes"],
            "start_seconds": d["start_seconds"],
            "import_seconds": d["import_seconds"],
            "archive_seconds": d["archive_seconds"],
            "stop_seconds": d["stop_seconds"],
        },
    }


def accuracy_table(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """For each tool and metric: the count of exact checks, and each check that is not exact."""
    table: dict[str, Any] = {}
    for row in rows:
        metric = table.setdefault(row["tool"], {}).setdefault(
            row["metric"], {"checks": 0, "exact": 0, "not_exact": []}
        )
        metric["checks"] += 1
        if row["match"]:
            metric["exact"] += 1
        else:
            metric["not_exact"].append(
                {"key": row["key"], "expected": row["expected"], "reported": row["reported"]}
            )
    return table


def mib(value: int) -> str:
    return f"{value / 2**20:.0f} MiB"


def report(run_id: str, days: list[str], summary: dict[str, Any]) -> str:
    lines = [
        f"# analytics: run `{run_id}`",
        "",
        "- Isolation check in each step: `pass`",
        f"- Condition: N1. Simulated days: {', '.join(days)}.",
        f"- Traffic: {summary['traffic']['requests']} requests in "
        f"{summary['traffic']['sessions']} sessions from {summary['traffic']['devices']} devices.",
        "",
        "## Accuracy",
        "",
        "| Tool | Metric | Exact checks | Not exact (key: expected / reported) |",
        "| --- | --- | --- | --- |",
    ]
    for tool, metrics in summary["accuracy"].items():
        for metric, values in metrics.items():
            wrong = ", ".join(
                f"{item['key']}: {item['expected']} / {item['reported']}"
                for item in values["not_exact"]
            )
            lines.append(
                f"| {tool} | {metric} | {values['exact']} of {values['checks']} | {wrong} |"
            )
    offspot, matomo, batch = (summary["cost"][k] for k in ("offspot", "matomo", "matomo-batch"))
    lines += [
        "",
        "## Cost",
        "",
        "| Measure | Offspot Metrics | Matomo, always on | Matomo, batch mode |",
        "| --- | --- | --- | --- |",
        f"| Working memory at rest | {mib(offspot['working_memory_at_rest_bytes'])}"
        f" | {mib(matomo['working_memory_at_rest_bytes'])}"
        f" | {mib(batch['working_memory_at_rest_bytes'])} |",
        f"| Working memory at peak | {mib(offspot['working_memory_peak_bytes'])}"
        f" | {mib(matomo['working_memory_peak_bytes'])}, and the importer"
        f" {mib(matomo['importer_peak_rss_bytes'])}"
        f" | {mib(batch['working_memory_peak_bytes'])}, and the importer"
        f" {mib(batch['importer_peak_rss_bytes'])} |",
        f"| CPU at rest, median, part of all VM CPUs | {offspot['cpu_at_rest_median']}"
        f" | {matomo['cpu_at_rest_median']} | 0 |",
        f"| Data on disk | {offspot['data_bytes']} bytes | {matomo['data_bytes']} bytes"
        " | The same |",
        f"| Software on disk | images {offspot['software_bytes']} bytes"
        f" | images {matomo['software_bytes']} bytes, code {matomo['code_bytes']} bytes"
        " | The same |",
        f"| Time | {offspot['seconds_until_final_report']} s to the final report"
        f" | import {matomo['import_seconds']['options']} s,"
        f" archive {matomo['archive_seconds']['options']} s"
        f" | start {batch['start_seconds']} s, import {batch['import_seconds']} s,"
        f" archive {batch['archive_seconds']} s, stop {batch['stop_seconds']} s |",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    isolation.require_lab_vm()
    run_id = f"analytics-{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    out, kept = HERE / "runs" / run_id, HERE / "results" / run_id
    out.mkdir(parents=True)
    kept.mkdir(parents=True)
    os.environ["OFFKEEP_LAB_CGROUP_PARENT"] = resources.SERVER_SLICE
    first_day = datetime.now(UTC).date() - timedelta(days=DAYS)
    days = [(first_day + timedelta(days=i)).isoformat() for i in range(DAYS)]
    manifest: dict[str, Any] = {
        "run_id": run_id,
        "started": utc_now(),
        "condition": "N1",
        "git": git_state(ROOT),
        "machine": machine_state(),
        "server_budget": resources.slice_state(),
        "simulated_days": days,
        "images": {p.name: p.images() for p in (KIWIX, CADDY, OFFSPOT, MATOMO)},
        "corpus": {
            zim: {"bytes": (CORPUS / f"{zim}.zim").stat().st_size}
            | {"sha256": sha256_file(CORPUS / f"{zim}.zim")}
            for zim in ZIMS
        },
    }
    results: dict[str, Any] = {}
    MATOMO.run("stop", "--timeout", "30")  # prepare.sh leaves it running. Step B starts it.
    OFFSPOT.run("stop", "--timeout", "30")
    try:
        isolation.set_mode(ROOT, "isolate")

        started = datetime.now(UTC)
        results["T"] = traffic(out, first_day) | {"wan": None}
        isolated_check(out, "T", [KIWIX, CADDY])
        results["T"]["wan"] = wan(started)
        replay = out / REPLAY_NAME
        print("T done", results["T"]["send"], results["T"]["replay"], flush=True)

        started = datetime.now(UTC)
        results["A"] = offspot_phase(out, replay, days)
        results["A"]["privacy"] = offspot_privacy(out)
        results["A"]["idle"] = idle_sample(out / "resources-A-idle.csv")
        results["A"]["memory_at_rest"] = resources.container_memory(CONTAINERS)
        results["A"]["wan"] = wan(started)
        print("A done", results["A"]["processing_seconds_until_final"], flush=True)
        OFFSPOT.run("stop")

        started = datetime.now(UTC)
        MATOMO.run("up", "--detach", "--wait", "--force-recreate")
        isolated_check(out, "B", [KIWIX, CADDY, MATOMO])
        results["B"] = matomo_phase(out, "B", replay, 1, [], days)
        results["B"]["idle"] = idle_sample(out / "resources-B-idle.csv")
        results["B"]["memory_at_rest"] = resources.container_memory(CONTAINERS)
        results["B"]["wan"] = wan(started)
        print("B done", results["B"]["import_seconds"], results["B"]["archive_seconds"], flush=True)

        started = datetime.now(UTC)
        isolated_check(out, "C", [KIWIX, CADDY, MATOMO])
        results["C"] = matomo_phase(out, "C", replay, 2, OPTIONS, days)
        results["C"]["privacy"] = matomo_privacy()
        results["C"]["ui_assets"] = matomo_ui_assets()
        results["C"]["idle"] = idle_sample(out / "resources-C-idle.csv")
        results["C"]["memory_at_rest"] = resources.container_memory(CONTAINERS)
        results["C"]["wan"] = wan(started)
        print("C done", results["C"]["import_seconds"], results["C"]["archive_seconds"], flush=True)

        started = datetime.now(UTC)
        isolated_check(out, "D", [KIWIX, CADDY, MATOMO])
        results["D"] = batch_phase(out, replay, days)
        MATOMO.up()  # to read the reports, as a reader who starts it on demand
        results["D"]["reports"] = matomo_reports(3, days)
        results["D"]["wan"] = wan(started)
        print("D done", results["D"]["start_seconds"], results["D"]["import_seconds"], flush=True)

        results["software_bytes"] = image_bytes([KIWIX, CADDY, OFFSPOT, MATOMO])
        truth = json.loads((out / "ground-truth.json").read_text("utf-8"))
        rows = accuracy(truth, results["A"], results["B"], results["C"], results["D"], days)
        results["accuracy"] = rows
        isolated_check(out, "after", [KIWIX, CADDY, MATOMO])

        summary = {
            "run_id": run_id,
            "isolation_check": "pass",
            "traffic": {
                "requests": len(truth["requests"]),
                "sessions": len(truth["sessions"]),
                "devices": len(truth["devices"]),
            },
            "accuracy": accuracy_table(rows),
            "cost": cost(results),
            "privacy": {"offspot": results["A"]["privacy"], "matomo": results["C"]["privacy"]},
            "wan_attempts": {step: results[step]["wan"]["count"] for step in "TABCD"},
            "matomo_ui": results["C"]["ui_assets"],
        }
        write_json(kept / "summary.json", summary)
        write_json(kept / "accuracy.json", rows)
        (kept / "report.md").write_text(report(run_id, days, summary), encoding="utf-8")
        shutil.copy2(out / "ground-truth.json", kept / "ground-truth.json")
        for text in out.glob("matomo-import-*.txt"):
            shutil.copy2(text, kept / text.name)
        for tool in TOOLS:
            mine = [r for r in rows if r["tool"] == tool]
            print(tool, f"{sum(r['match'] for r in mine)}/{len(mine)} exact", flush=True)
        print((kept / "report.md").read_text(encoding="utf-8"), flush=True)
    finally:
        isolation.set_mode(ROOT, "off")
        manifest |= {"finished": utc_now(), "isolation": CHECKS}
        write_json(kept / "manifest.json", manifest)
        write_json(out / "results.json", results)
        print(f"results in {kept}", flush=True)


if __name__ == "__main__":
    main()
