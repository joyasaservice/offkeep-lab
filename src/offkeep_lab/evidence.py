"""Evidence records: run directories, manifests and JSON files. Never stores credentials."""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def write_json(path: Path, data: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True, default=str) + "\n", "utf-8")
    return path


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _command(*args: str, cwd: Path | None = None) -> str | None:
    try:
        result = subprocess.run(args, capture_output=True, text=True, cwd=cwd, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def git_state(root: Path) -> dict[str, Any]:
    """Revision and working-tree changes. A repository without commits has no revision."""
    return {
        "revision": _command("git", "rev-parse", "HEAD", cwd=root),
        "status": _command("git", "status", "--porcelain", "--untracked-files=all", cwd=root),
        "diff": _command("git", "diff", "HEAD", cwd=root),
    }


def machine_state() -> dict[str, Any]:
    os_release: dict[str, str] = {}
    path = Path("/etc/os-release")
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            os_release[key] = value.strip('"')
    meminfo = Path("/proc/meminfo")
    memory_kib = None
    if meminfo.exists():
        first = meminfo.read_text(encoding="utf-8").splitlines()[0]
        memory_kib = int(first.split()[1])
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "kernel": platform.release(),
        "os_release": {k: os_release.get(k) for k in ("PRETTY_NAME", "VERSION_ID")},
        "cpus": _command("nproc"),
        "memory_bytes": memory_kib * 1024 if memory_kib else None,
        "disk": _command("df", "-B1", "--output=size,used,avail", "/"),
        "python": platform.python_version(),
        "docker": _command("docker", "version", "--format", "{{.Server.Version}}"),
        "compose": _command("docker", "compose", "version", "--short"),
        "uv": _command("uv", "--version"),
    }


def fixture_checksums(directory: Path) -> dict[str, dict[str, Any]]:
    return {
        path.name: {"bytes": path.stat().st_size, "sha256": sha256_file(path)}
        for path in sorted(directory.iterdir())
        if path.is_file() and path.name != "README.md"
    }
