"""Run the `updates` experiment in the lab VM.

Usage (in the VM, from the checkout):

    uv run --locked python experiments/updates/run.py prepare   # connected: tools and releases
    uv run --locked python experiments/updates/run.py run

`run` has 2 parts.
  Publisher, in N0: it builds the small fixture and the controlled follow-up release, then
  publishes one grouped update package for each step of the chain.
  Device, in N1: the firewall blocks the WAN. The small fixture checks each recovery case.
  baseline.py measures the full download and the whole-file patch. Then each memory ceiling
  gets a new collection with the July release and installs the 2 packages in sequence.
"""

from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import sys
import time
import tomllib
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from offkeep_lab import isolation
from offkeep_lab.evidence import git_state, machine_state, sha256_file, utc_now, write_json

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "experiments" / "updates"
SOURCES = ROOT / "lab" / "state" / "fixtures" / "zim-sources"
READER = ROOT / "lab" / "state" / "updates" / "kiwix-serve"
KIWIX_RECIPE = ROOT / "lab" / "apps" / "kiwix" / "compose.yaml"
GROUP_BYTES = 8_000_000
CEILINGS = (950_000_000, 800_000_000, 650_000_000, 500_000_000)
STEPS = ("ab", "bc")
STEP_NAMES = {"ab": "July to October", "bc": "October to the follow-up"}
READER_PORT = 8181


def archives() -> dict[str, dict[str, str]]:
    return tomllib.loads((HERE / "archives.toml").read_text(encoding="utf-8"))


def release(name: str) -> Path:
    return SOURCES / archives()[name]["file"]


def sh(command: list[str], log: Path | None = None) -> int:
    """Run a command. With `log`, save its output there and return the exit status."""
    if log is None:
        return subprocess.run(command, check=True).returncode
    with log.open("wb") as handle:
        return subprocess.run(command, stdout=handle, stderr=subprocess.STDOUT).returncode


def script_python() -> str:
    """The Python of the locked environment that the update scripts share."""
    found = subprocess.run(
        ["uv", "python", "find", "--script", str(HERE / "update_package.py")],
        capture_output=True,
        text=True,
        check=True,
    )
    return found.stdout.strip()


def prepare() -> None:
    isolation.require_lab_vm()
    sh(["sudo", "apt-get", "install", "-y", "-q", "xdelta3", "zstd", "time"])
    SOURCES.mkdir(parents=True, exist_ok=True)
    for spec in archives().values():
        target = SOURCES / spec["file"]
        if not target.exists():
            print(f"download {spec['file']}", flush=True)
            urllib.request.urlretrieve(spec["url"], target)
        if sha256_file(target) != spec["sha256"]:
            raise SystemExit(f"wrong SHA-256: {target}")
    # The stock reader: the kiwix-serve program of the pinned image, as a file.
    match = re.search(r"^\s*image: (\S+)$", KIWIX_RECIPE.read_text(encoding="utf-8"), re.MULTILINE)
    assert match
    READER.parent.mkdir(parents=True, exist_ok=True)
    container = subprocess.run(
        ["docker", "create", match.group(1)], capture_output=True, text=True, check=True
    ).stdout.strip()
    try:
        sh(["docker", "cp", f"{container}:/usr/local/bin/kiwix-serve", str(READER)])
    finally:
        sh(["docker", "rm", container])
    sh(["uv", "sync", "--locked", "--script", str(HERE / "update_package.py")])
    print(f"ready: {script_python()}", flush=True)


def publish(
    python: str, old: Path, new: Path, package: Path, out: Path, step: str
) -> dict[str, Any]:
    started = time.monotonic()
    done = subprocess.run(
        [
            python,
            str(HERE / "update_package.py"),
            "publish",
            str(old),
            str(package),
            "--target",
            str(new),
            "--group-bytes",
            str(GROUP_BYTES),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    (out / f"publish-{step}.log").write_text(done.stderr, encoding="utf-8")
    if done.returncode != 0:
        raise SystemExit(f"publish {step} failed: see publish-{step}.log")
    result: dict[str, Any] = json.loads(done.stdout)
    result["publish_seconds"] = round(time.monotonic() - started, 2)
    write_json(out / f"publish-{step}.json", result)
    return result


def reference_checks(python: str, out: Path) -> dict[str, Any]:
    """The reader checks on the published October release: the reference for the searches."""
    folder = out / "reference"
    folder.mkdir()
    (folder / "chemistry.zim").symlink_to(release("october"))
    with (folder / "reader.log").open("wb") as log:
        server = subprocess.Popen(
            [
                str(READER),
                "--address=127.0.0.1",
                f"--port={READER_PORT}",
                str(folder / "chemistry.zim"),
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 30
            while True:
                try:
                    with socket.create_connection(("127.0.0.1", READER_PORT), timeout=0.2):
                        break
                except OSError:
                    if time.monotonic() > deadline:
                        raise SystemExit("the reference reader did not start") from None
                    time.sleep(0.1)
            sh(
                [
                    python,
                    str(HERE / "updater_reader_check.py"),
                    "--base-url",
                    f"http://127.0.0.1:{READER_PORT}",
                    "--output",
                    str(folder / "reader.json"),
                ],
                folder / "check.log",
            )
        finally:
            server.terminate()
            server.wait(timeout=10)
    return json.loads((folder / "reader.json").read_text(encoding="utf-8"))


def searches(checks: dict[str, Any]) -> dict[str, list[tuple[str, str]]]:
    return {
        row["query"]: [(r["path"], r["title"]) for r in row["results"]]
        for row in checks["comparison_searches"]["queries"]
    }


def events(text: str) -> dict[str, int]:
    words = text.split()
    return dict(zip(words[::2], map(int, words[1::2]), strict=True))


def install_chain(
    python: str, out: Path, ceiling: int, packages: dict[str, dict[str, Any]], reference: Any
) -> list[dict[str, Any]]:
    """A new collection with the July release, then the 2 packages in sequence at one ceiling."""
    folder = out / str(ceiling)
    folder.mkdir()
    store = folder / "collection"
    sh([python, str(HERE / "update_package.py"), "init", str(release("july")), str(store)])
    rows: list[dict[str, Any]] = []
    for step in STEPS:
        package = packages[step]
        pin = package["manifest_sha256"]
        before = json.loads((store / "current.json").read_text(encoding="utf-8"))
        status = sh(
            [
                str(HERE / "measure.sh"),
                python,
                str(store),
                str(out / f"package-{step}"),
                str(folder / f"evidence-{step}"),
                pin,
                str(READER),
                str(ceiling),
            ],
            folder / f"client-{step}.log",
        )
        after = json.loads((store / "current.json").read_text(encoding="utf-8"))
        log = (folder / f"client-{step}.log").read_text(encoding="utf-8", errors="replace")
        service = re.search(r"Finished with result: (\S+)", log)
        row: dict[str, Any] = {
            "ceiling_bytes": ceiling,
            "step": step,
            "outcome": "pass" if status == 0 else "fail",
            "exit_status": status,
            "service_result": service.group(1) if service else None,
            "package_bytes": package["package_bytes"],
        }
        measured = folder / f"evidence-{step}" / "measurements.json"
        if measured.exists():
            m = json.loads(measured.read_text(encoding="utf-8"))
            row |= {
                "seconds": round(m["elapsed_s"], 2),
                "cgroup_peak_bytes": m["cgroup_peak"],
                "cgroup_events": events(m["cgroup_events"]),
                "rss_sample_peak_bytes": m["peak_tree_rss"],
                "extra_storage_peak_bytes": m["peak_extra_allocated"],
                "only_loopback": all(link["ifname"] == "lo" for link in m["links"]),
            }
        if status == 0:
            evidence = store / f"evidence-{pin}"
            result = json.loads((evidence / "result.json").read_text(encoding="utf-8"))
            reader = json.loads((evidence / "reader.json").read_text(encoding="utf-8"))
            row["checks"] = {
                "identity": result["target"] == package["target"]["sha256"]
                and after["logical_sha256"] == result["target"],
                "zimcheck": "Overall Test Status: Pass"
                in (evidence / "validate.log").read_text(encoding="utf-8", errors="replace"),
                "reader": bool(reader["ok"]),
                "search_order": searches(reader["checks"]) == searches(reference["checks"]),
            }
            row["stage_seconds"] = {k: round(v, 2) for k, v in result["stage_seconds"].items()}
            if not all(row["checks"].values()):
                row["outcome"] = "fail"
        else:
            # The old release must stay the current one, and it must stay readable.
            archive = store / "generations" / f"{after['logical_sha256']}.zim"
            row["old_release_kept"] = after == before and sha256_file(archive) == after["sha256"]
        rows.append(row)
        print(f"{ceiling} {step}: {row['outcome']} {row.get('seconds', '')}", flush=True)
        if status != 0:
            break
    for path in store.rglob("*"):
        if path.suffix in {".json", ".log"} and path.is_file():
            target = folder / "collection-evidence" / path.relative_to(store)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
    shutil.rmtree(store)
    return rows


def mb(value: int | None) -> str:
    return "" if value is None else f"{value / 1e6:.1f} MB"


def report(run_id: str, summary: dict[str, Any]) -> str:
    methods, installs = summary["methods"], summary["installs"]
    lines = [
        f"# updates: run `{run_id}`",
        "",
        f"- Firewall check before and after the device part: `{summary['isolation_check']}`",
        "- Conditions: the publisher part in N0, the device part in N1.",
        "  Each install ran in a network namespace with only the loopback interface.",
        f"- Group size: {GROUP_BYTES} bytes. MB is 1 000 000 bytes.",
        f"- Small fixture, 2 updates and 9 recovery cases: `{summary['small_fixture']['outcome']}`",
        "",
        "## Download for July to October",
        "",
        "| Method | Bytes to download | Part of the full download | Result |",
        "| --- | --- | --- | --- |",
    ]
    for name, info in methods.items():
        lines.append(
            f"| {name} | {info['download_bytes']} | {info['part_of_full']:.1%} | {info['status']} |"
        )
    lines += [
        "",
        "## Grouped update at each memory ceiling",
        "",
        "| Ceiling | Step | Outcome | Seconds | Cgroup peak | Extra storage at peak | 4 checks |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in installs:
        checks = row.get("checks")
        passed = f"{sum(checks.values())} of 4" if checks else ""
        if row["outcome"] == "fail" and "old_release_kept" in row:
            passed = f"old release kept: {'yes' if row['old_release_kept'] else 'no'}"
        failed = row["outcome"] == "fail" and row["service_result"]
        cause = f" ({row['service_result']})" if failed else ""
        lines.append(
            f"| {mb(row['ceiling_bytes'])} | {STEP_NAMES[row['step']]}"
            f" | `{row['outcome']}`{cause}"
            f" | {row.get('seconds', '')} | {mb(row.get('cgroup_peak_bytes'))}"
            f" | {mb(row.get('extra_storage_peak_bytes'))} | {passed} |"
        )
    smallest = summary["smallest_passing_ceiling_bytes"]
    lines += [
        "",
        f"Smallest ceiling at which the full chain passed: {mb(smallest) or 'none'}.",
        "",
    ]
    return "\n".join(lines)


def run() -> None:
    isolation.require_lab_vm()
    run_id = f"updates-{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    out, kept = HERE / "runs" / run_id, HERE / "results" / run_id
    out.mkdir(parents=True)
    kept.mkdir(parents=True)
    python = script_python()
    july, october = release("july"), release("october")
    inputs = [july, october, READER]

    def checksums() -> str:
        return "".join(f"{sha256_file(path)}  {path.relative_to(ROOT)}\n" for path in inputs)

    before = checksums()
    manifest: dict[str, Any] = {
        "run_id": run_id,
        "started": utc_now(),
        "conditions": {"publisher": "N0", "device": "N1"},
        "git": git_state(ROOT),
        "machine": machine_state(),
        "group_bytes": GROUP_BYTES,
        "ceilings_bytes": list(CEILINGS),
        "releases": archives(),
        "reader_sha256": sha256_file(READER),
    }
    summary: dict[str, Any] = {"run_id": run_id}
    try:
        # Publisher part, N0.
        sh([python, str(HERE / "update_fixture.py"), "small", str(october), str(out / "small-fx")])
        sh([python, str(HERE / "update_fixture.py"), "followup", str(october), str(out / "next")])
        followup = out / "next" / "followup.zim"
        packages = {
            "ab": publish(python, july, october, out / "package-ab", out, "ab"),
            "bc": publish(python, october, followup, out / "package-bc", out, "bc"),
        }
        print("published", {k: v["package_bytes"] for k, v in packages.items()}, flush=True)

        # Device part, N1.
        isolation.set_mode(ROOT, "isolate")
        probes = {"before": isolation.collect([], [])}
        small = sh(
            [
                "sudo",
                "unshare",
                "--net",
                "bash",
                "-c",
                f"ip link set lo up; exec sudo -u lab {python} {HERE / 'update_recovery_probe.py'}"
                f" {out / 'small-fx'} {out / 'small'} --reader {READER}"
                f" --group-bytes {GROUP_BYTES}",
            ],
            out / "small.log",
        )
        small_report = out / "small" / "report.json"
        cases: list[Any] = (
            json.loads(small_report.read_text())["cases"] if small_report.exists() else []
        )
        summary["small_fixture"] = {"outcome": "pass" if small == 0 else "fail", "cases": cases}
        print("small fixture", summary["small_fixture"]["outcome"], flush=True)

        sh(["python3", str(HERE / "baseline.py"), str(july), str(october), str(out / "baseline")])
        baseline = json.loads((out / "baseline" / "baseline.json").read_text(encoding="utf-8"))
        full = baseline["target"]["bytes"]
        summary["methods"] = {
            "Full download": baseline["methods"]["full"],
            "Whole-file patch, xdelta3": baseline["methods"]["xdelta3"],
            "Whole-file patch, zstd": baseline["methods"]["zstd"],
        }
        for name, info in summary["methods"].items():
            runs = info["applications"]
            summary["methods"][name] = {
                "download_bytes": info["delivery_bytes"],
                "part_of_full": info["delivery_bytes"] / full,
                "status": info.get("status"),
                "apply_seconds_median": info.get("median_elapsed_seconds"),
                "apply_rss_peak_bytes": max((r["peak_rss_bytes"] for r in runs), default=None),
            }

        reference = reference_checks(python, out)
        installs: list[dict[str, Any]] = []
        for ceiling in CEILINGS:
            installs += install_chain(python, out, ceiling, packages, reference)
        probes["after"] = isolation.collect([], [])
        isolated = not any(
            probe.get("reachable")
            for group in probes.values()
            for probe in group
            if str(probe["kind"]).startswith("external")
        )
        manifest["isolation"] = {"verified": isolated, "probes": probes}
        grouped = packages["ab"]["package_bytes"]
        summary["methods"]["Grouped update"] = {
            "download_bytes": grouped,
            "part_of_full": grouped / full,
            "status": "pass"
            if any(r["outcome"] == "pass" and r["step"] == "ab" for r in installs)
            else "fail",
        }
        passing = [
            ceiling
            for ceiling in CEILINGS
            if [r["outcome"] for r in installs if r["ceiling_bytes"] == ceiling] == ["pass"] * 2
        ]
        summary |= {
            "isolation_check": "pass" if isolated else "fail",
            "packages": {
                step: {k: p[k] for k in ("package_bytes", "manifest_bytes", "publish_seconds")}
                for step, p in packages.items()
            },
            "installs": installs,
            "smallest_passing_ceiling_bytes": min(passing) if passing else None,
        }
        write_json(kept / "summary.json", summary)
        write_json(
            kept / "checks.json",
            [
                {k: r.get(k) for k in ("ceiling_bytes", "step", "outcome", "checks")}
                for r in installs
            ],
        )
        (kept / "report.md").write_text(report(run_id, summary), encoding="utf-8")
        print((kept / "report.md").read_text(encoding="utf-8"), flush=True)
    finally:
        isolation.set_mode(ROOT, "off")
        after = checksums()
        (kept / "inputs.sha256").write_text(
            f"# before the run\n{before}# after the run\n{after}", encoding="utf-8"
        )
        manifest |= {"finished": utc_now(), "inputs_unchanged": before == after}
        write_json(kept / "manifest.json", manifest)
        print(f"results in {kept}", flush=True)


if __name__ == "__main__":
    {"prepare": prepare, "run": run}[sys.argv[1]]()
