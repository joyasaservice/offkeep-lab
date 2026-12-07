"""Measure the 2 methods that need no new code, on one pair of releases: the full download and
the whole-file binary patch (xdelta3 and zstd).

    python3 experiments/updates/baseline.py OLD.zim NEW.zim NEW_OUTPUT_DIR

Each method runs 3 times. A method passes if each output has the SHA-256 of the new release.
"""

from __future__ import annotations

import hashlib
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

# The zstd decoder needs a window that holds the old release.
ZSTD_MEMORY = "256MB"


def sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def identity(path: Path) -> dict[str, Any]:
    stat = path.stat()
    return {
        "path": str(path),
        "bytes": stat.st_size,
        "allocated_bytes": stat.st_blocks * 512,
        "sha256": sha256(path),
    }


def execute(command: list[str], log: Path, output: Path | None = None) -> dict[str, Any]:
    """Measure tool usage after exec; include output fsync in elapsed time."""
    usage_file = log.with_suffix(".usage.json")
    measured_command = command
    if sys.platform == "linux":
        # Direct wait4 RSS includes the Python parent's pre-exec memory footprint.
        # GNU time execs first, then spawns the measured tool from its small process.
        measured_command = [
            "/usr/bin/time",
            "-o",
            str(usage_file),
            "-f",
            '{"user_seconds":%U,"system_seconds":%S,"peak_rss_kib":%M,'
            '"input_blocks":%I,"output_blocks":%O}',
            "--",
            *command,
        ]
    started = time.monotonic()
    with log.open("wb") as handle:
        process = subprocess.Popen(measured_command, stdout=handle, stderr=subprocess.STDOUT)
        _, status, usage = os.wait4(process.pid, 0)
        process.returncode = os.waitstatus_to_exitcode(status)
        if process.returncode == 0 and output is not None:
            with output.open("rb") as result:
                os.fsync(result.fileno())
    result = {
        "command": command,
        "returncode": process.returncode,
        "elapsed_seconds": time.monotonic() - started,
        "user_seconds": usage.ru_utime,
        "system_seconds": usage.ru_stime,
        "peak_rss_bytes": usage.ru_maxrss * (1024 if sys.platform == "linux" else 1),
        "block_input_bytes": usage.ru_inblock * 512,
        "block_output_bytes": usage.ru_oublock * 512,
        "log": log.name,
    }
    if sys.platform == "linux":
        # GNU time prepends a diagnostic on non-zero exits; the last line is JSON.
        child = json.loads(usage_file.read_text().splitlines()[-1])
        result.update(
            user_seconds=child["user_seconds"],
            system_seconds=child["system_seconds"],
            peak_rss_bytes=child["peak_rss_kib"] * 1024,
            block_input_bytes=child["input_blocks"] * 512,
            block_output_bytes=child["output_blocks"] * 512,
        )
    return result


def commands(
    method: str, old: Path, new: Path, patch: Path, output: Path
) -> tuple[list[str], list[str]]:
    if method == "xdelta3":
        return (
            ["xdelta3", "-e", "-s", str(old), str(new), str(patch)],
            ["xdelta3", "-d", "-s", str(old), str(patch), str(output)],
        )
    if method == "zstd":
        return (
            ["zstd", "-3", "-T1", f"--patch-from={old}", str(new), "-o", str(patch)],
            ["zstd", "-d", f"--patch-from={old}", str(patch), "-o", str(output)],
        )
    copy = (
        "import shutil,sys; "
        "src=open(sys.argv[1],'rb'); dst=open(sys.argv[2],'xb'); "
        "shutil.copyfileobj(src,dst,1024*1024); dst.close(); src.close()"
    )
    return [], [sys.executable, "-c", copy, str(new), str(output)]


def compare(
    old: Path, new: Path, directory: Path, zstd_memory: str | None = None
) -> dict[str, Any]:
    directory.mkdir()
    old_info, target = identity(old), identity(new)
    # This same-offset metric is descriptive only; shifted bytes can still be reused by a delta.
    differences = 0
    with old.open("rb") as left, new.open("rb") as right:
        while True:
            a, b = left.read(1 << 20), right.read(1 << 20)
            if not a and not b:
                break
            differences += sum(x != y for x, y in zip(a, b, strict=False)) + abs(len(a) - len(b))
    methods = ["full", "xdelta3", "zstd"]
    results: dict[str, Any] = {}
    for method in methods:
        patch = directory / f"{method}.patch"
        generation, _ = commands(method, old, new, patch, directory / "unused")
        info: dict[str, Any] = {"applications": []}
        if generation:
            info["generation"] = execute(generation, directory / f"{method}-generate.log", patch)
            if info["generation"]["returncode"] != 0:
                info["status"] = "generation-failed"
                results[method] = info
                continue
            info["patch"] = identity(patch)
        info["delivery_bytes"] = patch.stat().st_size if generation else target["bytes"]
        info["delivery_fraction"] = info["delivery_bytes"] / target["bytes"]
        results[method] = info
    for repeat in range(3):
        for method in methods[repeat:] + methods[:repeat]:
            info = results[method]
            if info.get("status") == "generation-failed":
                continue
            patch = directory / f"{method}.patch"
            output = directory / f"{method}-{repeat}.zim"
            _, application = commands(method, old, new, patch, output)
            if method == "zstd" and zstd_memory is not None:
                application.insert(1, f"--memory={zstd_memory}")
            run = execute(application, directory / f"{method}-{repeat}.log", output)
            run["repeat"] = repeat
            run["matches_target"] = False
            if run["returncode"] == 0:
                run["output"] = identity(output)
                run["matches_target"] = run["output"]["sha256"] == target["sha256"]
                patch_bytes = patch.stat().st_size if method != "full" else 0
                patch_allocated = patch.stat().st_blocks * 512 if method != "full" else 0
                run["logical_reconstruction_bytes"] = output.stat().st_size
                run["modelled_additional_file_bytes"] = patch_bytes + output.stat().st_size
                run["modelled_total_file_bytes"] = (
                    old_info["bytes"] + run["modelled_additional_file_bytes"]
                )
                run["end_allocated_file_bytes"] = (
                    old_info["allocated_bytes"] + patch_allocated + output.stat().st_blocks * 512
                )
            info["applications"].append(run)
            output.unlink(missing_ok=True)
    for info in results.values():
        runs = info["applications"]
        if runs:
            info["status"] = "pass" if all(r["matches_target"] for r in runs) else "fail"
            info["median_elapsed_seconds"] = statistics.median(r["elapsed_seconds"] for r in runs)
    return {
        "old": old_info,
        "target": target,
        "same_offset_differing_bytes": differences,
        "methods": results,
    }


def main() -> None:
    old, new, output = (Path(argument).resolve() for argument in sys.argv[1:4])
    if not Path("/etc/offkeep-lab-vm").is_file():
        raise SystemExit("Run this in the disposable lab VM")
    result = compare(old, new, output, ZSTD_MEMORY)
    (output / "baseline.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    for method, info in result["methods"].items():
        print(method, info.get("status"), info.get("delivery_bytes"), flush=True)


if __name__ == "__main__":
    main()
