# /// script
# requires-python = ">=3.13"
# dependencies = ["libzim==4.1.0"]
# ///
"""Measure a complete update inside an externally imposed Linux memory cgroup."""

from __future__ import annotations

import argparse
import importlib
import ipaddress
import json
import os
import shutil
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

from update_package import atomic_json
from updater_core import digest, require


def io_counts() -> dict[str, int]:
    return {
        k: int(v)
        for k, v in (line.split(":") for line in Path("/proc/self/io").read_text().splitlines())
    }


def allocation(root: Path) -> int:
    total = 0
    for path in root.rglob("*"):
        with suppress(FileNotFoundError):
            total += path.lstat().st_blocks * 512
    return total


def tree_rss(pid: int, proc: Path = Path("/proc")) -> int:
    """Sample each descendant process once, including children of native threads."""
    pending = [pid]
    seen: set[int] = set()
    total = 0
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        try:
            status = (proc / str(current) / "status").read_text()
            total += next(
                int(line.split()[1]) * 1024
                for line in status.splitlines()
                if line.startswith("VmRSS:")
            )
        except (FileNotFoundError, ProcessLookupError, StopIteration):
            pass
        for thread in (proc / str(current) / "task").glob("*"):
            with suppress(FileNotFoundError, ProcessLookupError):
                pending.extend(int(p) for p in (thread / "children").read_text().split())
    return total


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("store", type=Path)
    parser.add_argument("package", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--trusted-manifest", required=True)
    parser.add_argument("--reader", type=Path, required=True)
    parser.add_argument("--memory-max", type=int, default=950_000_000)
    args = parser.parse_args()
    require(Path("/etc/offkeep-lab-vm").exists(), "Requires lab VM")
    links = json.loads(subprocess.check_output(["ip", "-j", "link"]))
    routes = [
        json.loads(subprocess.check_output(["ip", f, "-j", "route", "show", "table", "all"]))
        for f in ("-4", "-6")
    ]
    require(
        all(x["ifname"] == "lo" for x in links)
        and all(
            r.get("dev") == "lo"
            and ipaddress.ip_network(r.get("dst", "0.0.0.0/0"), strict=False).is_loopback
            for table in routes
            for r in table
        ),
        "Requires isolated network namespace",
    )
    group = Path("/sys/fs/cgroup") / Path("/proc/self/cgroup").read_text().strip().split("::", 1)[
        1
    ].lstrip("/")
    memory_limit = int((group / "memory.max").read_text())
    page_size = os.sysconf("SC_PAGE_SIZE")
    require(memory_limit == args.memory_max // page_size * page_size, "Unexpected cgroup limit")
    require((group / "memory.swap.max").read_text().strip() == "0", "Swap must be disabled")
    args.output.mkdir(parents=True, exist_ok=False)
    store = args.store.resolve()
    initial_allocated = allocation(store)
    before = io_counts()
    started = time.monotonic()
    command = [
        sys.executable,
        str(Path(__file__).with_name("update_package.py")),
        "install",
        str(store),
        str(args.package.resolve()),
        "--trusted-manifest",
        args.trusted_manifest,
        "--reader",
        str(args.reader.resolve()),
    ]
    report: dict[str, Any] = {
        "command": command,
        "links": links,
        "routes": routes,
        "sample_interval_s": 0.1,
        "memory_max": memory_limit,
        "swap_max": 0,
        "initial_store_allocated": initial_allocated,
        "peak_store_allocated": initial_allocated,
        "peak_tree_rss": 0,
        "source_sha256": {p.name: digest(p) for p in Path(__file__).parent.glob("update*.py")},
        "manifest_sha256": args.trusted_manifest,
    }
    report["libzim_versions"] = importlib.import_module("libzim").get_versions()
    report["tool_versions"] = {}
    for label, version_command in (
        ("xdelta3", ["xdelta3", "-V"]),
        ("zimcheck", ["zimcheck", "--version"]),
        ("reader", [str(args.reader.resolve()), "--version"]),
    ):
        version = subprocess.run(version_command, text=True, capture_output=True, check=True)
        report["tool_versions"][label] = version.stdout + version.stderr
    report["reader_sha256"] = digest(args.reader)
    provenance = args.output / "provenance"
    provenance.mkdir()
    names = [
        *report["source_sha256"],
        "zimlayout.py",
        "measure.sh",
        "update_measure.py.lock",
    ]
    for name in names:
        source = Path(__file__).parent / name
        shutil.copyfile(source, provenance / name)
        report["source_sha256"][name] = digest(source)
    for manifest in sorted(args.package.glob("manifest.json*")):
        shutil.copyfile(manifest, args.output / manifest.name)
    with (
        (args.output / "install.log").open("wb") as log,
        (args.output / "samples.jsonl").open("w") as samples,
    ):
        child = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
        tick = 0
        while child.poll() is None:
            rss, disk = tree_rss(os.getpid()), allocation(store)
            report["peak_tree_rss"] = max(report["peak_tree_rss"], rss)
            report["peak_store_allocated"] = max(report["peak_store_allocated"], disk)
            if tick % 10 == 0:
                samples.write(
                    json.dumps(
                        {
                            "seconds": time.monotonic() - started,
                            "rss": rss,
                            "allocated": disk,
                            "cgroup_current": int((group / "memory.current").read_text()),
                        }
                    )
                    + "\n"
                )
                samples.flush()
            tick += 1
            time.sleep(0.1)
    after = io_counts()
    report.update(
        returncode=child.returncode,
        elapsed_s=time.monotonic() - started,
        cgroup_peak=int((group / "memory.peak").read_text()),
        cgroup_events=(group / "memory.events").read_text(),
        io={k: after[k] - before[k] for k in before},
        final_store_allocated=allocation(store),
    )
    report["peak_extra_allocated"] = report["peak_store_allocated"] - initial_allocated
    atomic_json(args.output / "measurements.json", report)
    print(json.dumps(report, indent=2), flush=True)
    sys.exit(child.returncode)


if __name__ == "__main__":
    main()
