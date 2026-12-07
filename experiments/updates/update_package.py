# /// script
# requires-python = ">=3.13"
# dependencies = ["libzim==4.1.0"]
# ///
"""Offline v2/v5 publisher and restartable, single-collection Linux installer.

The manifest SHA-256 is a required out-of-band trust anchor. This prototype does
not distribute keys or implement a download client. Run integration work in the lab VM.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from updater_core import canonical_digest, digest, extract, rebuild, require

ROOT = Path(__file__).resolve().parents[2]
CHECKPOINTS = ("extract", "apply", "rebuild", "validate", "generation", "current", "cleanup")


def sync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_bytes(path: Path, data: bytes) -> None:
    temporary = path.with_name(path.name + ".pending")
    with temporary.open("wb") as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())
    os.replace(temporary, path)
    sync_dir(path.parent)


def atomic_json(path: Path, value: Any, compact: bool = False) -> None:
    temporary = path.with_suffix(".pending")
    with temporary.open("w") as output:
        if compact:
            json.dump(value, output, sort_keys=True, separators=(",", ":"))
        else:
            json.dump(value, output, sort_keys=True, indent=2)
        output.write("\n")
        output.flush()
        os.fsync(output.fileno())
    os.replace(temporary, path)
    sync_dir(path.parent)


def identity(path: Path) -> dict[str, Any]:
    return {"bytes": path.stat().st_size, "sha256": digest(path)}


def checked_package(package: Path, trusted_hash: str) -> dict[str, Any]:
    from update_groups import MANIFEST, read_manifest, validate

    grouped = package / MANIFEST
    if grouped.exists():
        # Authenticate the compressed bytes before decompressing anything.
        require(digest(grouped) == trusted_hash, "Untrusted manifest")
        grouped_value = read_manifest(grouped)
        validate(grouped_value, package)
        return grouped_value
    manifest = package / "manifest.json"
    require(digest(manifest) == trusted_hash, "Untrusted manifest")
    value: dict[str, Any] = json.loads(manifest.read_text())
    require(value.get("format") == "offkeep-update-2", "Unsupported package format")
    require(value.get("codec") == "xdelta3", "Unsupported codec")
    for name in ("base", "target", "patch"):
        item = value[name]
        require(type(item["bytes"]) is int and item["bytes"] > 0, "Invalid size")
        sha = item["sha256"]
        require(
            isinstance(sha, str) and len(sha) == 64 and all(c in "0123456789abcdef" for c in sha),
            "Invalid digest",
        )
    require(identity(package / "delta.xdelta") == value["patch"], "Corrupt patch")
    return value


def publish(
    old: Path, target: Path, output: Path, reader_profile: str = "chemistry"
) -> dict[str, Any]:
    output.mkdir(parents=True, exist_ok=False)
    base, new = output / "base.stream", output / "target.stream"
    extract(old, base, 2)
    extract(target, new, 2)
    patch = output / "delta.xdelta"
    # The large source window is publisher-only. The receiver uses a bounded cache.
    command = [
        "xdelta3",
        "-D",
        "-9",
        "-e",
        "-B",
        str(max(16777216, base.stat().st_size)),
        "-W",
        "16777216",
        "-s",
        str(base),
        str(new),
        str(patch),
    ]
    subprocess.run(command, check=True)
    with patch.open("rb") as handle:
        os.fsync(handle.fileno())
    value = {
        "format": "offkeep-update-2",
        "reader_profile": reader_profile,
        "codec": "xdelta3",
        "base": identity(base),
        "target": identity(new),
        "patch": identity(patch),
        "publisher_old": identity(old),
        "publisher_target": identity(target),
        "encode_command": command,
        "extra_space_bytes": max(
            base.stat().st_size + new.stat().st_size,
            new.stat().st_size + 3 * target.stat().st_size,
        )
        + 64_000_000,
    }
    new.unlink()
    subprocess.run(
        ["xdelta3", "-D", "-R", "-d", "-B", "805306368", "-s", str(base), str(patch), str(new)],
        check=True,
    )
    require(identity(new) == value["target"], "Publisher round trip failed")
    atomic_json(output / "manifest.json", value)
    base.unlink()
    new.unlink()
    sync_dir(output)
    return {"manifest_sha256": digest(output / "manifest.json"), **value}


def initialise(archive: Path, store: Path) -> None:
    store.mkdir(parents=True, exist_ok=False)
    generations = store / "generations"
    generations.mkdir()
    logical = canonical_digest(archive)
    destination = generations / f"{logical}.zim"
    shutil.copyfile(archive, destination)
    with destination.open("rb") as handle:
        os.fsync(handle.fileno())
    sync_dir(generations)
    atomic_json(store / "current.json", {"logical_sha256": logical, **identity(destination)})


def current_archive(store: Path) -> tuple[dict[str, Any], Path]:
    current: dict[str, Any] = json.loads((store / "current.json").read_text())
    logical = current["logical_sha256"]
    require(
        isinstance(logical, str)
        and len(logical) == 64
        and all(c in "0123456789abcdef" for c in logical),
        "Invalid installed identity",
    )
    path = store / "generations" / f"{logical}.zim"
    require(identity(path) == {k: current[k] for k in ("bytes", "sha256")}, "Installed ZIM changed")
    return current, path


def reader_smoke(candidate: Path, work: Path, reader: Path, profile: str) -> None:
    folder = work / "reader"
    folder.mkdir()
    (folder / "chemistry.zim").symlink_to(candidate)
    with (work / "reader.log").open("wb") as log:
        server = subprocess.Popen(
            [str(reader), "--address=127.0.0.1", "--port=8181", str(folder / "chemistry.zim")],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 30
            while True:
                require(server.poll() is None, "Reader exited")
                try:
                    with socket.create_connection(("127.0.0.1", 8181), timeout=0.2):
                        break
                except OSError:
                    require(time.monotonic() < deadline, "Reader startup timed out")
                    time.sleep(0.1)
            if profile == "fixture":
                from updater_reader_check import get_json, request, search_results

                base = "http://127.0.0.1:8181"
                status, _, body, final = request(base + "/content/chemistry/alias", 30)
                require(status == 200 and b"chemistry" in body.lower(), "Fixture navigation")
                require(final.endswith("/Chemistry"), "Fixture redirect")
                suggestions = get_json(
                    base, "/suggest", {"content": "chemistry", "term": "Chemistry"}, 30
                )
                require(
                    any(row.get("path") == "Chemistry" for row in suggestions), "Fixture titles"
                )
                rows = search_results(base, "chemistry", "chemistry", 5, 30)
                require(any(row.get("path") == "Chemistry" for row in rows), "Fixture search")
                atomic_json(work / "reader.json", {"ok": True, "profile": profile})
                return
            require(profile == "chemistry", "Unsupported reader profile")
            subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "experiments/updates/updater_reader_check.py"),
                    "--base-url",
                    "http://127.0.0.1:8181",
                    "--output",
                    str(work / "reader.json"),
                ],
                check=True,
            )
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


def worker(stage: str, store: Path, package: Path, trusted_hash: str, reader: Path) -> None:
    spec = checked_package(package, trusted_hash)
    work = store / f"work-{trusted_hash}"
    base, target, candidate = (work / n for n in ("base.stream", "target.stream", "candidate.zim"))
    if spec["format"] == "offkeep-update-5" and stage != "validate":
        from update_groups import load_plan, prepare_plan, rebuild_grouped

        _, archive = current_archive(store)
        if stage == "extract":
            # Verify the installed base and derive the receiver plan in one canonical pass.
            prepare_plan(archive, spec, work / "plan.state")
        elif stage == "rebuild":
            rebuild_grouped(archive, load_plan(work / "plan.state", spec), package, work)
        else:
            require(stage == "apply", "Unknown worker stage")
            # Application is lazy during rebuild; retain v2 installer checkpoints.
        return
    if stage == "extract":
        _, archive = current_archive(store)
        extract(archive, base, 2)
        require(identity(base) == spec["base"], "Wrong canonical base")
    elif stage == "apply":
        subprocess.run(
            [
                "xdelta3",
                "-D",
                "-R",
                "-d",
                "-B",
                "805306368",
                "-s",
                str(base),
                str(package / "delta.xdelta"),
                str(target),
            ],
            check=True,
        )
        with target.open("rb") as handle:
            os.fsync(handle.fileno())
        require(identity(target) == spec["target"], "Target stream mismatch")
        base.unlink()
    elif stage == "rebuild":
        rebuild(target, candidate)
    elif stage == "validate":
        require(canonical_digest(candidate) == spec["target"]["sha256"], "Rebuilt content differs")
        subprocess.run(["zimcheck", "-I", "-C", "-M", "-F", "-P", "-L", str(candidate)], check=True)
        reader_smoke(candidate, work, reader, spec["reader_profile"])
    else:
        raise ValueError("Unknown worker stage")


def install(
    store: Path,
    package: Path,
    trusted_hash: str,
    reader: Path,
    stop_after: str | None = None,
) -> dict[str, Any]:
    """Serialise updates; retry incomplete work, never expose an unchecked archive."""
    spec = checked_package(package, trusted_hash)
    require(reader.is_file(), "Stock reader binary required")
    with (store / "update.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        current, archive = current_archive(store)
        work = store / f"work-{trusted_hash}"
        target_id = spec["target"]["sha256"]
        journal = store / "journal.json"

        def checkpoint(stage: str) -> None:
            atomic_json(journal, {"package": trusted_hash, "stage": stage, "target": target_id})
            if stop_after == stage:
                os._exit(86)  # Deliberate process interruption; no Python clean-up.

        if current["logical_sha256"] == target_id:
            require(canonical_digest(archive) == target_id, "Installed target differs")
            if work.exists():
                shutil.rmtree(work)
            checkpoint("cleanup")
            return {"status": "already-installed", "target": target_id}
        require(current["logical_sha256"] == spec["base"]["sha256"], "Wrong installed base")
        # Only discard this exact package's private scratch directory on retry.
        if work.exists():
            shutil.rmtree(work)
        require(shutil.disk_usage(store).free >= spec["extra_space_bytes"], "Insufficient storage")
        work.mkdir()
        (work / "tmp").mkdir()
        timings: dict[str, float] = {}
        for stage in CHECKPOINTS[:4]:
            started = time.monotonic()
            with (work / f"{stage}.log").open("wb") as log:
                subprocess.run(
                    [
                        sys.executable,
                        str(Path(__file__).resolve()),
                        "worker",
                        str(store),
                        str(package),
                        "--trusted-manifest",
                        trusted_hash,
                        "--reader",
                        str(reader),
                        "--stage",
                        stage,
                    ],
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    check=True,
                    env={**os.environ, "TMPDIR": str(work / "tmp")},
                )
            timings[stage] = time.monotonic() - started
            checkpoint(stage)
        candidate = work / "candidate.zim"
        target = store / "generations" / f"{target_id}.zim"
        if target.exists():
            require(canonical_digest(target) == target_id, "Existing generation differs")
            candidate.unlink()
        else:
            os.replace(candidate, target)
        sync_dir(target.parent)
        checkpoint("generation")
        result = {"status": "installed", "target": target_id, "stage_seconds": timings}
        # Preserve logs and reader evidence outside disposable working data.
        evidence = store / f"evidence-{trusted_hash}"
        evidence.mkdir(exist_ok=True)
        for path in work.iterdir():
            if path.suffix in {".log", ".json"}:
                shutil.copyfile(path, evidence / path.name)
        atomic_json(evidence / "result.json", result)
        atomic_json(store / "previous.json", current)
        atomic_json(store / "current.json", {"logical_sha256": target_id, **identity(target)})
        checkpoint("current")
        shutil.rmtree(work)
        checkpoint("cleanup")
        return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["publish", "init", "install", "worker"])
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    parser.add_argument("--target", type=Path)
    parser.add_argument("--group-bytes", type=int, help="Publish v5 with bounded payload groups")
    parser.add_argument("--per-entry", action="store_true", help="Do not group different entries")
    parser.add_argument("--reader-profile", choices=["chemistry", "fixture"], default="chemistry")
    parser.add_argument("--trusted-manifest")
    parser.add_argument("--reader", type=Path)
    parser.add_argument("--stage", choices=CHECKPOINTS[:4])
    parser.add_argument("--stop-after", choices=CHECKPOINTS)
    args = parser.parse_args()
    require(
        args.action == "publish" or (args.group_bytes is None and not args.per_entry),
        "Grouping options apply only to publishing; install uses authenticated package settings",
    )
    require(Path("/etc/offkeep-lab-vm").exists(), "Requires the disposable lab VM")
    first, second = args.first.resolve(), args.second.resolve()
    if args.action == "publish":
        require(args.target is not None, "Target required")
        require(
            not args.per_entry or args.group_bytes is not None, "--per-entry needs --group-bytes"
        )
        if args.group_bytes is not None:
            from update_groups import publish as publish_grouped

            result = publish_grouped(
                first,
                args.target.resolve(),
                second,
                args.group_bytes,
                args.reader_profile,
                args.per_entry,
            )
        else:
            result = publish(first, args.target.resolve(), second, args.reader_profile)
        print(json.dumps(result, indent=2))
    elif args.action == "init":
        initialise(first, second)
    else:
        require(
            bool(args.trusted_manifest) and args.reader is not None, "Trust pin and reader required"
        )
        assert args.reader is not None
        if args.action == "worker":
            worker(args.stage, first, second, args.trusted_manifest, args.reader.resolve())
        else:
            print(
                json.dumps(
                    install(
                        first,
                        second,
                        args.trusted_manifest,
                        args.reader.resolve(),
                        args.stop_after,
                    ),
                    indent=2,
                )
            )


if __name__ == "__main__":
    main()
