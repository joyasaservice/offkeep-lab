"""Independent, bounded payload groups, package format 5; no expanded receiver streams.

Publisher scratch is deliberately outside the receiver budget. The v5 manifest does
not repeat the base record table: the receiver derives it from its verified installed
archive, applies a record and front-listing delta, and recomputes the deterministic
group layout. Only groups that are not plain copies carry codec data or a patch file.
The manifest is compact JSON in an xz container; the trust pin covers the xz bytes.

The receiver keeps a byte-bounded LRU of decoded groups on disk and serialises cache
access; providers may request any slice repeatedly. Directory metadata and native
libzim/index memory are NOT bounded by group_bytes. Native item.content may
decompress a complete input cluster.
"""

from __future__ import annotations

import json
import lzma
import os
import shutil
import subprocess
import sys
import threading
import zlib
from collections import OrderedDict
from collections.abc import Callable
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, cast

from updater_core import (
    BLOCK,
    archive_records,
    canonical_records,
    digest,
    exact,
    extract,
    parse_stream,
    rebuild_records,
    require,
)

FORMAT = "offkeep-update-5"
MANIFEST = "manifest.json.xz"
# Decompression bounds for the authenticated manifest: output size and decoder memory.
MAX_MANIFEST_JSON = 256_000_000
MANIFEST_MEMLIMIT = 64 * 1024 * 1024
MAX_GROUP = 64_000_000
# xdelta3 rejects -B source windows below 512 KiB.
XDELTA_MIN_SOURCE_WINDOW = 524_288
# Decoded groups retained on disk: at least two group bounds, so the writer's cluster
# reads and its lagging index reads can straddle a group boundary without re-decoding.
CACHE_FLOOR = 16_777_216
# Record fields derived by the receiver or covered by group and canonical hashes.
DERIVED_FIELDS = {"offset", "front_positions", "sha256", "pieces", "path"}
RECORD_FIELDS = {"title", "group", "redirect", "bytes", "mimetype"}


def identity(path: Path) -> dict[str, Any]:
    return {"bytes": path.stat().st_size, "sha256": digest(path)}


def valid_identity(value: Any, maximum: int | None = None) -> None:
    require(isinstance(value, dict), "Invalid identity")
    size, sha = value.get("bytes"), value.get("sha256")
    require(type(size) is int and size >= 0, "Invalid size")
    require(maximum is None or size <= maximum, "Group size exceeds bound")
    require(
        isinstance(sha, str) and len(sha) == 64 and all(c in "0123456789abcdef" for c in sha),
        "Invalid digest",
    )


def cache_capacity(limit: int) -> int:
    return max(2 * limit, CACHE_FLOOR)


def patch_name(index: int) -> str:
    return f"group-{index:06d}.patch"


def write_manifest(path: Path, value: dict[str, Any]) -> None:
    from update_package import atomic_bytes

    data = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    require(len(data) <= MAX_MANIFEST_JSON, "Manifest too large")
    # Preset 6 uses an 8 MiB dictionary: small decoder memory, deterministic output.
    atomic_bytes(path, lzma.compress(data, format=lzma.FORMAT_XZ, preset=6))


def read_manifest(path: Path) -> dict[str, Any]:
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=MANIFEST_MEMLIMIT)
    data = decoder.decompress(path.read_bytes(), MAX_MANIFEST_JSON + 1)
    require(decoder.eof and len(data) <= MAX_MANIFEST_JSON, "Invalid or oversized manifest")
    require(not decoder.unused_data, "Trailing manifest data")
    value = json.loads(data)
    return as_dict(value, "Invalid manifest")


def partition(
    old: dict[str, Any], new: dict[str, Any], limit: int, per_entry: bool = False
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Explicit path-based dependencies; split oversized entries, bound both sides."""
    require(type(limit) is int and 1 <= limit <= MAX_GROUP, "Invalid group bound")
    groups: list[dict[str, Any]] = []
    records: dict[str, Any] = {}
    group: dict[str, Any] = {"sources": [], "targets": [], "source_bytes": 0, "target_bytes": 0}

    def flush() -> None:
        nonlocal group
        if group["target_bytes"]:
            groups.append(group)
            group = {"sources": [], "targets": [], "source_bytes": 0, "target_bytes": 0}

    for key in sorted(new):
        record = {k: v for k, v in new[key].items() if k != "offset"}
        records[key] = record
        if "redirect" in record:
            continue
        pieces: list[dict[str, Any]] = []
        record["pieces"] = pieces
        base = old.get(key, {})
        old_size = base.get("bytes", 0)
        offset = 0
        while offset < record["bytes"]:
            size = min(limit, record["bytes"] - offset)
            source_size = min(size, max(0, old_size - offset))
            if group["target_bytes"] + size > limit or group["source_bytes"] + source_size > limit:
                flush()
            pieces.append({"group": len(groups), "offset": group["target_bytes"], "bytes": size})
            group["targets"].append({"path": key, "offset": offset, "bytes": size})
            if source_size:
                group["sources"].append({"path": key, "offset": offset, "bytes": source_size})
            group["source_bytes"] += source_size
            group["target_bytes"] += size
            offset += size
        if per_entry:
            flush()
    flush()
    return groups, records


def listing(records: dict[str, Any]) -> list[str]:
    """Front-article listing as record keys in listing order."""
    ordered = sorted(
        (position, key) for key, record in records.items() for position in record["front_positions"]
    )
    require([p for p, _ in ordered] == list(range(len(ordered))), "Invalid listing order")
    return [key for _, key in ordered]


def encode_listing(base: list[str], target: list[str]) -> list[dict[str, Any]]:
    operations: list[dict[str, Any]] = []
    matcher = SequenceMatcher(None, base, target, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            operations.append({"copy": [i1, i2]})
        elif j2 > j1:
            operations.append({"insert": target[j1:j2]})
    return operations


def decode_listing(base: list[str], operations: list[dict[str, Any]]) -> list[str]:
    result: list[str] = []
    for operation in operations:
        if "copy" in operation:
            start, end = operation["copy"]
            result.extend(base[start:end])
        else:
            result.extend(operation["insert"])
    return result


def visible(record: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in record.items() if k not in {"offset", "front_positions", "pieces"}}


def write_slices(
    path: Path, slices: list[dict[str, Any]], read_at: Callable[[str, int, int], bytes]
) -> None:
    with path.open("xb") as output:
        for part in slices:
            position, remaining = part["offset"], part["bytes"]
            while remaining:
                size = min(BLOCK, remaining)
                data = read_at(part["path"], position, size)
                require(len(data) == size, "Truncated source slice")
                output.write(data)
                position += size
                remaining -= size


def decode(group: dict[str, Any], base: Path, patch: Path, output: Path, limit: int) -> None:
    """Decode one group. Receiver copy groups carry sizes only; others carry hashes."""
    expected = group["target_bytes"]
    require(expected <= limit, "Group size exceeds bound")
    if "base" in group:
        require(identity(base) == group["base"], "Wrong group base")
    if group["codec"] == "copy":
        require(base.stat().st_size == expected, "Invalid copy group")
        shutil.copyfile(base, output)
    else:
        require(identity(patch) == group["patch"], "Corrupt group patch")
        if group["codec"] == "zlib":
            decoder = zlib.decompressobj()
            data = decoder.decompress(patch.read_bytes(), expected + 1)
            require(len(data) == expected and decoder.eof, "Invalid replacement length")
            require(not decoder.unused_data and not decoder.unconsumed_tail, "Trailing replacement")
            output.write_bytes(data)
        else:
            require(group["codec"] == "xdelta3", "Unsupported group codec")

            # Use a fresh interpreter, not preexec_fn inside a threaded writer process.
            subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import os,resource,sys; n=int(sys.argv[1]); "
                    "resource.setrlimit(resource.RLIMIT_FSIZE,(n,n)); "
                    "os.execvp(sys.argv[2],sys.argv[2:])",
                    str(expected),
                    "xdelta3",
                    "-D",
                    "-R",
                    "-d",
                    "-B",
                    str(max(XDELTA_MIN_SOURCE_WINDOW, limit)),
                    "-s",
                    str(base),
                    str(patch),
                    str(output),
                ],
                check=True,
            )
    if "target" in group:
        require(identity(output) == group["target"], "Wrong group target")
    else:
        require(output.stat().st_size == expected, "Wrong group size")


def publish(
    old: Path,
    target: Path,
    output: Path,
    limit: int,
    reader_profile: str = "chemistry",
    per_entry: bool = False,
) -> dict[str, Any]:
    from update_package import sync_dir

    require(type(limit) is int and 1 <= limit <= MAX_GROUP, "Invalid group bound")
    output.mkdir(parents=True, exist_ok=False)
    scratch = output / "publisher-scratch"
    scratch.mkdir()
    base_stream, target_stream = scratch / "base.stream", scratch / "target.stream"
    extract(old, base_stream, 2)
    extract(target, target_stream, 2)
    _, old_records = parse_stream(base_stream)
    header, new_records = parse_stream(target_stream)
    groups, records = partition(old_records, new_records, limit, per_entry)

    def reader(stream: Path, inventory: dict[str, Any]) -> Callable[[str, int, int], bytes]:
        def read_at(key: str, offset: int, size: int) -> bytes:
            with stream.open("rb") as source:
                source.seek(inventory[key]["offset"] + offset)
                return exact(source, size)

        return read_at

    coded: list[dict[str, Any]] = []
    for index, group in enumerate(groups):
        base, new, delta, replacement, verified = (
            scratch / name for name in ("base", "new", "delta", "replacement", "verified")
        )
        write_slices(base, group["sources"], reader(base_stream, old_records))
        write_slices(new, group.pop("targets"), reader(target_stream, new_records))
        group.update(base=identity(base), target=identity(new))
        patch = output / patch_name(index)
        if group["base"] == group["target"]:
            group["codec"] = "copy"
            decode(group, base, patch, verified, limit)
        else:
            replacement.write_bytes(zlib.compress(new.read_bytes(), 9))
            subprocess.run(
                [
                    "xdelta3",
                    "-D",
                    "-9",
                    "-e",
                    "-B",
                    str(max(XDELTA_MIN_SOURCE_WINDOW, limit)),
                    "-W",
                    str(max(16384, min(limit, 1_048_576))),
                    "-s",
                    str(base),
                    str(new),
                    str(delta),
                ],
                check=True,
            )
            chosen = delta if delta.stat().st_size < replacement.stat().st_size else replacement
            group["codec"] = "xdelta3" if chosen == delta else "zlib"
            shutil.copyfile(chosen, patch)
            group["patch"] = identity(patch)
            entry = {
                "group": index,
                "codec": group["codec"],
                "target": group["target"],
                "patch": group["patch"],
            }
            if group["codec"] == "zlib":
                # A full replacement has no source dependency at the receiver.
                group["sources"] = []
                del group["base"]
            else:
                entry["base"] = group["base"]
            coded.append(entry)
            decode(group, base, patch, verified, limit)
            with patch.open("rb") as file:
                os.fsync(file.fileno())
        for file in (base, new, delta, replacement, verified):
            file.unlink(missing_ok=True)
    base_view = {
        key: {k: v for k, v in r.items() if k != "offset"} for key, r in old_records.items()
    }
    changed = {
        key: {k: v for k, v in record.items() if k not in DERIVED_FIELDS}
        for key, record in records.items()
        if key not in old_records or visible(old_records[key]) != visible(record)
    }
    value: dict[str, Any] = {
        "format": FORMAT,
        "codec": "grouped",
        "group_bytes": limit,
        "per_entry": per_entry,
        "reader_profile": reader_profile,
        "base": identity(base_stream),
        "target": identity(target_stream),
        "publisher_old": identity(old),
        "publisher_target": identity(target),
        "header": header,
        "removed": sorted(set(old_records) - set(records)),
        "changed": changed,
        "listing": encode_listing(listing(old_records), listing(new_records)),
        "groups": len(groups),
        "coded": coded,
        # Conservative heuristic, NOT a proven native writer/index scratch bound. It
        # includes the receiver plan state and the decoded-group cache.
        "extra_space_bytes": 3 * target.stat().st_size
        + 2 * limit
        + cache_capacity(limit)
        + 64_000_000,
    }
    shutil.rmtree(scratch)
    validate(value, output)
    # The receiver must derive exactly the publisher's records and group layout.
    derived = plan(value, base_view)
    require(len(derived["records"]) == len(records), "Receiver plan differs: record count")
    for key, record in records.items():
        expected = {k: v for k, v in record.items() if k != "sha256"}
        require(expected == derived["records"].get(key), f"Receiver plan differs: {key}")
    for index, group in enumerate(groups):
        mine = derived["groups"][index]
        require(
            mine["codec"] == group["codec"]
            and mine["sources"] == group["sources"]
            and mine["target_bytes"] == group["target_bytes"],
            f"Receiver plan differs: group {index}",
        )
    write_manifest(output / MANIFEST, value)
    sync_dir(output)
    return {
        "manifest_sha256": digest(output / MANIFEST),
        "format": value["format"],
        "groups": len(groups),
        "coded_groups": len(coded),
        "changed_records": len(changed),
        "removed_records": len(value["removed"]),
        "group_bytes": limit,
        "manifest_bytes": (output / MANIFEST).stat().st_size,
        "manifest_json_bytes": len(json.dumps(value, sort_keys=True, separators=(",", ":"))),
        "package_bytes": sum(p.stat().st_size for p in output.iterdir()),
        "base": value["base"],
        "target": value["target"],
    }


def as_dict(value: Any, message: str) -> dict[str, Any]:
    require(isinstance(value, dict), message)
    return cast(dict[str, Any], value)


def as_list(value: Any, message: str) -> list[Any]:
    require(isinstance(value, list), message)
    return cast(list[Any], value)


def valid_record(key: Any, value: Any) -> None:
    require(
        isinstance(key, str) and len(key) > 2 and key[:2] in {"C/", "M/", "W/"},
        "Invalid record path",
    )
    record = as_dict(value, "Invalid record fields")
    require(set(record) <= RECORD_FIELDS, "Invalid record fields")
    require(isinstance(record.get("title"), str), "Invalid record title")
    require("group" not in record or isinstance(record["group"], str), "Invalid record group")
    if "redirect" in record:
        require(isinstance(record["redirect"], str), "Invalid redirect")
        require("bytes" not in record and "mimetype" not in record, "Redirect payload")
    else:
        require(type(record.get("bytes")) is int and record["bytes"] >= 0, "Invalid size")
        require(isinstance(record.get("mimetype"), str), "Missing MIME type")
        # Stock metadata API consumes whole values; make that exception explicit and bounded.
        require(not key.startswith("M/") or record["bytes"] <= BLOCK, "Oversized metadata")


def validate(spec: dict[str, Any], package: Path) -> None:
    """Check manifest structure and package files before any base data is consumed."""
    require(spec.get("format") == FORMAT and spec.get("codec") == "grouped", "Unsupported codec")
    limit: Any = spec.get("group_bytes")
    require(type(limit) is int and 1 <= limit <= MAX_GROUP, "Invalid group bound")
    require(type(spec.get("per_entry")) is bool, "Invalid per-entry flag")
    for key in ("base", "target"):
        valid_identity(spec.get(key))
    require(
        type(spec.get("extra_space_bytes")) is int and spec["extra_space_bytes"] > 0,
        "Invalid space estimate",
    )
    require(spec.get("reader_profile") in {"fixture", "chemistry"}, "Unsupported reader profile")
    header = as_dict(spec.get("header"), "Bad header")
    require(
        header.get("version") == 2
        and type(header.get("entry_count")) is int
        and header["entry_count"] >= 0
        and isinstance(header.get("main_entry"), str),
        "Bad header",
    )
    removed = as_list(spec.get("removed"), "Invalid removed records")
    require(
        all(isinstance(k, str) for k in removed) and removed == sorted(set(removed)),
        "Invalid removed records",
    )
    changed = as_dict(spec.get("changed"), "Invalid changed records")
    for key, record in changed.items():
        valid_record(key, record)
    require(not set(removed) & set(changed), "Record both removed and changed")
    for value in as_list(spec.get("listing"), "Invalid listing delta"):
        operation = as_dict(value, "Invalid listing operation")
        require(len(operation) == 1, "Invalid listing operation")
        if "copy" in operation:
            span = as_list(operation["copy"], "Invalid listing copy")
            require(
                len(span) == 2 and all(type(i) is int for i in span) and 0 <= span[0] < span[1],
                "Invalid listing copy",
            )
        else:
            keys = as_list(operation.get("insert"), "Invalid listing insert")
            require(bool(keys) and all(isinstance(k, str) for k in keys), "Invalid listing insert")
    count: Any = spec.get("groups")
    require(type(count) is int and count >= 0, "Invalid group count")
    previous = -1
    expected_files = {MANIFEST}
    for value in as_list(spec.get("coded"), "Invalid coded groups"):
        entry = as_dict(value, "Invalid coded group")
        index: Any = entry.get("group")
        require(type(index) is int and previous < index < count, "Bad or out-of-order group")
        previous = index
        codec = entry.get("codec")
        require(codec in {"xdelta3", "zlib"}, "Unsupported group codec")
        require(
            set(entry)
            == {"group", "codec", "target", "patch"} | ({"base"} if codec == "xdelta3" else set()),
            "Invalid coded group fields",
        )
        valid_identity(entry["target"], limit)
        require(entry["target"]["bytes"] > 0, "Empty group")
        valid_identity(entry["patch"], 2 * limit + BLOCK)
        if codec == "xdelta3":
            valid_identity(entry["base"], limit)
        name = patch_name(index)
        expected_files.add(name)
        require(identity(package / name) == entry["patch"], "Corrupt group patch")
    # The manifest itself is pinned and read by the installer; check the payload files.
    present = {p.name for p in package.iterdir()} - {MANIFEST}
    require(present == expected_files - {MANIFEST}, "Missing or unexpected package files")


def plan(spec: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    """Derive target records and the group layout from the verified base record table."""
    removed = set(spec["removed"])
    require(removed <= base.keys(), "Removed record absent from base")
    target: dict[str, Any] = {
        key: {k: v for k, v in record.items() if k not in {"sha256", "front_positions"}}
        for key, record in base.items()
        if key not in removed
    }
    for key, record in spec["changed"].items():
        target[key] = {"path": key, **record}
    for record in target.values():
        record["front_positions"] = []
    base_listing = listing(base)
    for operation in spec["listing"]:
        if "copy" in operation:
            require(operation["copy"][1] <= len(base_listing), "Listing copy outside base")
    for position, key in enumerate(decode_listing(base_listing, spec["listing"])):
        require(key in target and key.startswith("C/"), "Invalid front article")
        target[key]["front_positions"].append(position)
    header = spec["header"]
    require(len(target) == header["entry_count"], "Bad header")
    require(header["main_entry"] in target, "Missing main entry")
    for key, record in target.items():
        if "redirect" in record:
            require(record["redirect"] in target, "Dangling redirect")
        else:
            require(not key.startswith("M/") or record["bytes"] <= BLOCK, "Oversized metadata")
    limit = spec["group_bytes"]
    groups, records = partition(base, dict(sorted(target.items())), limit, spec["per_entry"])
    require(len(groups) == spec["groups"], "Group layout differs")
    for group in groups:
        del group["targets"], group["source_bytes"]
        group["codec"] = "copy"
    for entry in cast(list[dict[str, Any]], spec["coded"]):
        selected = groups[cast(int, entry["group"])]
        selected.update({k: v for k, v in entry.items() if k != "group"})
        require(entry["target"]["bytes"] == selected["target_bytes"], "Group size differs")
        if entry["codec"] == "zlib":
            selected["sources"] = []
        else:
            parts = cast(list[dict[str, int]], selected["sources"])
            sources = sum(part["bytes"] for part in parts)
            require(sources == entry["base"]["bytes"], "Group base size differs")
    for group in groups:
        if group["codec"] == "copy":
            sources = sum(part["bytes"] for part in group["sources"])
            require(sources == group["target_bytes"], "Invalid copy group")
    return {"header": header, "group_bytes": limit, "records": records, "groups": groups}


class GroupCache:
    """Byte-bounded LRU of decoded groups, irrespective of provider order/lifetime.

    Copy out each requested slice under the lock. No provider keeps an open cache
    file, so eviction never leaves unlinked files consuming hidden disk space. During a
    miss, disk use is at most the retained groups plus one source and one target group.
    """

    def __init__(
        self,
        spec: dict[str, Any],
        package: Path,
        work: Path,
        source: Callable[[str, int, int], bytes],
        capacity: int | None = None,
    ) -> None:
        self.spec, self.package, self.work, self.source = spec, package, work, source
        self.capacity = capacity if capacity is not None else cache_capacity(spec["group_bytes"])
        require(self.capacity >= spec["group_bytes"], "Cache smaller than one group")
        self.work.mkdir()
        self.lock = threading.Lock()
        self.decoded: OrderedDict[int, int] = OrderedDict()
        self.cached_bytes = 0
        self.peak_cached_bytes = 0
        self.decodes = 0

    def path(self, index: int) -> Path:
        return self.work / f"group-{index:06d}"

    def load(self, index: int) -> Path:
        target = self.path(index)
        if index in self.decoded:
            self.decoded.move_to_end(index)
            return target
        group = self.spec["groups"][index]
        size = group["target_bytes"]
        while self.decoded and self.cached_bytes + size > self.capacity:
            evicted, evicted_size = self.decoded.popitem(last=False)
            self.path(evicted).unlink()
            self.cached_bytes -= evicted_size
        base = self.work / "base"
        try:
            write_slices(base, group["sources"], self.source)
            decode(
                group,
                base,
                self.package / patch_name(index),
                target,
                self.spec["group_bytes"],
            )
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        finally:
            base.unlink(missing_ok=True)
        self.decoded[index] = size
        self.cached_bytes += size
        self.peak_cached_bytes = max(self.peak_cached_bytes, self.cached_bytes)
        self.decodes += 1
        return target

    def read(self, record: dict[str, Any], offset: int, size: int) -> bytes:
        require(
            0 <= offset <= record["bytes"] and 0 <= size <= record["bytes"] - offset,
            "Read outside entry",
        )
        require(size <= BLOCK, "Oversized provider read")
        result = bytearray()
        position = 0
        with self.lock:
            for part in record["pieces"]:
                end = position + part["bytes"]
                if offset < end and size:
                    count = min(size, end - offset)
                    with self.load(part["group"]).open("rb") as handle:
                        handle.seek(part["offset"] + offset - position)
                        result.extend(exact(handle, count))
                    offset += count
                    size -= count
                position = end
            require(size == 0, "Incomplete entry pieces")
        return bytes(result)


def prepare_plan(archive: Path, spec: dict[str, Any], destination: Path) -> None:
    """Verify the installed base and store the derived receiver plan for this attempt."""
    from update_package import atomic_json

    base_digest, _, base = canonical_records(archive)
    require(base_digest == spec["base"]["sha256"], "Wrong canonical base")
    atomic_json(destination, {"base": base_digest, "plan": plan(spec, base)}, compact=True)


def load_plan(path: Path, spec: dict[str, Any]) -> dict[str, Any]:
    # The installer discards scratch before every attempt; this file is from this attempt.
    state = json.loads(path.read_text())
    require(state.get("base") == spec["base"]["sha256"], "Plan for a different base")
    return state["plan"]


def rebuild_grouped(archive_path: Path, plan: dict[str, Any], package: Path, work: Path) -> None:
    archive, _, keys, _ = archive_records(archive_path)
    ids = {key: index for index, key in enumerate(keys)}

    def source(key: str, offset: int, size: int) -> bytes:
        require(key in ids, "Missing source entry")
        entry = archive.get_entry_by_id(ids[key])
        require(not entry.is_redirect, "Source is redirect")
        item = entry.get_item()
        require(offset + size <= item.size, "Read outside source")
        # Slice the buffer before copying. Native decompression still works by cluster.
        return bytes(item.content[offset : offset + size])

    cache = GroupCache(plan, package, work / "groups", source)
    records = plan["records"]
    fronts = {key for key, record in records.items() if record["front_positions"]}
    rebuild_records(plan["header"], records, work / "candidate.zim", cache.read, fronts, workers=1)
    from update_package import atomic_json

    atomic_json(
        work / "groups.json",
        {
            "decoded_groups": cache.decodes,
            "groups": len(plan["groups"]),
            "cache_capacity": cache.capacity,
            "peak_cached_bytes": cache.peak_cached_bytes,
        },
    )
    shutil.rmtree(cache.work)
