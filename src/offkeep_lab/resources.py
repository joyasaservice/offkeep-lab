"""Continuous resource sampling inside the lab VM, from cgroup v2 and /proc.

Raw samples are cumulative counters, so utilisation can be recomputed for any interval:

- CPU: `cpu_usec` is CPU time used since the cgroup (or the VM) started. Utilisation over an
  interval is delta CPU time / (delta wall time x VM CPU count), i.e. a fraction of the whole
  VM's CPU capacity. Multiply by the CPU count for "cores in use".
- Memory: `memory_bytes` is cgroup `memory.current` (includes page cache) for containers and
  MemTotal - MemAvailable for the VM.
"""

from __future__ import annotations

import csv
import itertools
import math
import os
import statistics
import subprocess
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

CGROUP_FS = Path("/sys/fs/cgroup")
# Docker's systemd driver puts containers in system.slice, or in the slice named by Compose's
# cgroup_parent. SERVER_SLICE is the shared server budget (lab/network/labserver.slice).
SERVER_SLICE = "labserver.slice"
CONTAINER_PARENTS = ("system.slice", SERVER_SLICE)
FIELDS = ("time", "scope", "cpu_usec", "memory_bytes")


def _vm_cpu_usec() -> int:
    """Busy CPU time of the whole VM (everything except idle and iowait), in microseconds."""
    values = [int(v) for v in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
    busy = sum(values) - values[3] - values[4]
    return busy * 1_000_000 // os.sysconf("SC_CLK_TCK")


def _vm_memory_bytes() -> int:
    info: dict[str, int] = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        key, _, rest = line.partition(":")
        info[key] = int(rest.split()[0]) * 1024
    return info["MemTotal"] - info["MemAvailable"]


def _read_int(path: Path, key: str | None = None) -> int | None:
    try:
        text = path.read_text()
    except OSError:
        return None
    if key is None:
        return int(text.strip())
    for line in text.splitlines():
        name, _, value = line.partition(" ")
        if name == key:
            return int(value)
    return None


def container_cgroup(container_id: str) -> Path | None:
    for parent in CONTAINER_PARENTS:
        path = CGROUP_FS / parent / f"docker-{container_id}.scope"
        if path.is_dir():
            return path
    return None


def slice_state(name: str = SERVER_SLICE) -> dict[str, Any] | None:
    """Kernel-tracked memory peak and OOM events of a slice; None if it does not exist.

    memory.peak catches spikes that a 1 s sampler can miss. It is the peak since the slice was
    created, so compare before/after values rather than reading it as a per-condition peak.
    """
    path = CGROUP_FS / name
    if not path.is_dir():
        return None
    events: dict[str, int] = {}
    for line in (path / "memory.events").read_text().splitlines():
        key, _, value = line.partition(" ")
        events[key] = int(value)
    return {
        "memory_max": (path / "memory.max").read_text().strip(),
        "cpu_max": (path / "cpu.max").read_text().strip(),
        "memory_peak_bytes": _read_int(path / "memory.peak"),
        "memory_events": events,
    }


def running_containers() -> dict[str, str]:
    """Map of container name to full ID for every running container."""
    result = subprocess.run(
        ["docker", "ps", "--no-trunc", "--format", "{{.Names}} {{.ID}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    pairs = (line.split() for line in result.stdout.splitlines() if line.strip())
    return {name: cid for name, cid in pairs}


class Sampler:
    """Background thread writing one row per scope per interval to a CSV file."""

    def __init__(self, path: Path, interval_s: float = 1.0) -> None:
        self.path = path
        self.interval_s = interval_s
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="resource-sampler", daemon=True)
        self._containers: dict[str, str] = {}
        self._refreshed = 0.0

    def __enter__(self) -> Sampler:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join(timeout=10)

    def _loop(self) -> None:
        with self.path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(FIELDS)
            next_tick = time.monotonic()
            while not self._stop.is_set():
                self._sample(writer)
                handle.flush()
                next_tick += self.interval_s
                self._stop.wait(max(0.0, next_tick - time.monotonic()))

    def _sample(self, writer: Any) -> None:
        now = time.time()
        # Containers restart during edit-and-restart and N3, so refresh IDs every 5 s.
        if now - self._refreshed > 5:
            self._containers = running_containers()
            self._refreshed = now
        writer.writerow((f"{now:.3f}", "vm", _vm_cpu_usec(), _vm_memory_bytes()))
        scopes = [(f"slice:{SERVER_SLICE}", CGROUP_FS / SERVER_SLICE)]
        scopes += [(name, container_cgroup(cid)) for name, cid in sorted(self._containers.items())]
        for name, path in scopes:
            if path is None:
                continue
            cpu = _read_int(path / "cpu.stat", "usage_usec")
            memory = _read_int(path / "memory.current")
            if cpu is not None and memory is not None:
                writer.writerow((f"{now:.3f}", name, cpu, memory))


def nearest_rank(values: list[float], quantile: float) -> float:
    """Nearest-rank quantile (no interpolation): the value at rank ceil(q x n)."""
    ordered = sorted(values)
    rank = max(1, math.ceil(quantile * len(ordered)))
    return ordered[rank - 1]


def summarise(path: Path, cpus: int) -> dict[str, Any]:
    """Per-scope CPU utilisation and memory from a sample file.

    CPU utilisation per interval is a fraction of total VM capacity (`cpus` CPUs). Intervals
    where a container's counter went backwards (it restarted) are skipped.
    """
    rows: dict[str, list[tuple[float, int, int]]] = defaultdict(list)
    with path.open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            rows[row["scope"]].append(
                (float(row["time"]), int(row["cpu_usec"]), int(row["memory_bytes"]))
            )
    summary: dict[str, Any] = {}
    for scope, samples in sorted(rows.items()):
        utilisation: list[float] = []
        for (t0, c0, _), (t1, c1, _) in itertools.pairwise(samples):
            if c1 >= c0 and t1 > t0:
                utilisation.append((c1 - c0) / ((t1 - t0) * 1_000_000 * cpus))
        memory = [m for _, _, m in samples]
        summary[scope] = {
            "samples": len(samples),
            "cpu_intervals": len(utilisation),
            "cpu_median": round(statistics.median(utilisation), 4) if utilisation else None,
            "cpu_p95": round(nearest_rank(utilisation, 0.95), 4) if utilisation else None,
            "cpu_max": round(max(utilisation), 4) if utilisation else None,
            "memory_median_bytes": int(statistics.median(memory)),
            "memory_max_bytes": max(memory),
        }
    return {
        "cpu_denominator": f"{cpus} VM CPUs (1.0 = all CPUs busy)",
        "quantile_method": "nearest-rank",
        "scopes": summary,
    }


def container_memory(prefix: str) -> dict[str, dict[str, int]]:
    """Anonymous (working) and file-backed (page cache) memory of running containers.

    Only containers whose name starts with `prefix` (e.g. "offkeep-") are included. The 1 s
    Sampler records `memory.current`, which mixes the two.

    `shmem_bytes` is shared memory, such as PHP's opcache. The kernel counts it in `file`, but
    it is working memory: it cannot be dropped like page cache. Add it to `anon_bytes` when
    comparing services that use it with ones that do not.
    """
    memory: dict[str, dict[str, int]] = {}
    for name, cid in running_containers().items():
        cgroup = container_cgroup(cid) if name.startswith(prefix) else None
        if cgroup is None:
            continue
        stat = dict(line.split() for line in (cgroup / "memory.stat").read_text().splitlines())
        memory[name] = {
            "anon_bytes": int(stat["anon"]),
            "file_bytes": int(stat["file"]),
            "shmem_bytes": int(stat["shmem"]),
        }
    return memory


class AnonPeak:
    """Highest anonymous memory per container (name prefix), sampled every 0.1 s.

    `peak_working` is the highest anonymous plus shared memory (see container_memory).
    """

    def __init__(self, prefix: str) -> None:
        self.prefix = prefix
        self.peak: dict[str, int] = {}
        self.peak_working: dict[str, int] = {}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="anon-peak", daemon=True)

    def __enter__(self) -> AnonPeak:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join(timeout=10)

    def _loop(self) -> None:
        while not self._stop.is_set():
            for name, memory in container_memory(self.prefix).items():
                self.peak[name] = max(self.peak.get(name, 0), memory["anon_bytes"])
                working = memory["anon_bytes"] + memory["shmem_bytes"]
                self.peak_working[name] = max(self.peak_working.get(name, 0), working)
            self._stop.wait(0.1)
