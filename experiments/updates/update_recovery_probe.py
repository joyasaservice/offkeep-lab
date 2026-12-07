# /// script
# requires-python = ">=3.13"
# dependencies = ["libzim==4.1.0"]
# ///
"""Exercise real subprocess interruption and successive updates on small lab ZIMs."""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from update_package import CHECKPOINTS, atomic_json, current_archive, initialise, publish
from updater_core import canonical_digest, digest, require


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--reader", type=Path, required=True)
    parser.add_argument("--group-bytes", type=int)
    parser.add_argument("--per-entry", action="store_true")
    args = parser.parse_args()
    require(Path("/etc/offkeep-lab-vm").exists(), "Requires lab VM")
    args.output.mkdir(parents=True, exist_ok=False)
    fixtures, root = args.fixtures.resolve(), args.output.resolve()
    require(not args.per_entry or args.group_bytes is not None, "--per-entry needs --group-bytes")

    def make_package(old: Path, new: Path, destination: Path) -> dict[str, Any]:
        if args.group_bytes is None:
            return publish(old, new, destination, "fixture")
        from update_groups import publish as publish_grouped

        return publish_grouped(old, new, destination, args.group_bytes, "fixture", args.per_entry)

    first = make_package(fixtures / "0.zim", fixtures / "1.zim", root / "ab")
    second = make_package(fixtures / "1.zim", fixtures / "2.zim", root / "bc")
    report: dict[str, Any] = {"packages": [first, second], "cases": []}

    def command(store: Path, package: str, pin: str) -> list[str]:
        return [
            sys.executable,
            str(Path(__file__).with_name("update_package.py")),
            "install",
            str(store),
            str(root / package),
            "--trusted-manifest",
            pin,
            "--reader",
            str(args.reader.resolve()),
        ]

    def run(command: list[str], log: Path) -> int:
        with log.open("wb") as handle:
            return subprocess.run(command, stdout=handle, stderr=subprocess.STDOUT).returncode

    store = root / "chain"
    initialise(fixtures / "0.zim", store)
    for label, package in (("ab", first), ("bc", second)):
        status = run(command(store, label, package["manifest_sha256"]), root / f"chain-{label}.log")
        require(status == 0, f"Chain {label} failed")
        _, archive = current_archive(store)
        require(canonical_digest(archive) == package["target"]["sha256"], "Chain identity differs")
        report["cases"].append({"case": f"chain-{label}", "ok": True})
        atomic_json(root / "report.json", report)

    for point in (*CHECKPOINTS, "active-rebuild", "active-validate"):
        store = root / point
        initialise(fixtures / "0.zim", store)
        cmd = command(store, "ab", first["manifest_sha256"])
        if point in CHECKPOINTS:
            status = run([*cmd, "--stop-after", point], root / f"{point}-interrupted.log")
            require(status == 86, f"Expected checkpoint interruption: {point}")
        else:
            stage = point.removeprefix("active-")
            with (root / f"{point}-interrupted.log").open("wb") as log:
                child = subprocess.Popen(
                    cmd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True
                )
                deadline = time.monotonic() + 60
                try:
                    while True:
                        require(child.poll() is None, f"Exited before interruption: {point}")
                        marker = store / f"work-{first['manifest_sha256']}" / f"{stage}.log"
                        children = (
                            Path(f"/proc/{child.pid}/task/{child.pid}/children").read_text().split()
                        )
                        running = False
                        for pid in children:
                            try:
                                arguments = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
                                running |= b"worker" in arguments and stage.encode() in arguments
                            except FileNotFoundError:
                                pass
                        if marker.exists() and running:
                            os.killpg(child.pid, signal.SIGKILL)
                            child.wait()
                            break
                        require(time.monotonic() < deadline, "Interruption timed out")
                        time.sleep(0.001)
                finally:
                    if child.poll() is None:
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait()
        current, archive = current_archive(store)
        expected = first["target" if point in {"current", "cleanup"} else "base"]["sha256"]
        require(current["logical_sha256"] == expected, "Wrong current after interruption")
        require(canonical_digest(archive) == expected, "Unreadable generation after interruption")
        require(run(cmd, root / f"{point}-retry.log") == 0, f"Retry failed: {point}")
        _, archive = current_archive(store)
        require(canonical_digest(archive) == first["target"]["sha256"], "Retry identity differs")
        report["cases"].append({"case": point, "ok": True})
        atomic_json(root / "report.json", report)
    report["source_sha256"] = {p.name: digest(p) for p in Path(__file__).parent.glob("update*.py")}
    report["ok"] = True
    atomic_json(root / "report.json", report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
