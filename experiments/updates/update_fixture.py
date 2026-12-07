# /// script
# requires-python = ">=3.13"
# dependencies = ["libzim==4.1.0"]
# ///
"""Prepare a small three-generation fixture or a controlled chemistry follow-up."""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
from typing import Any

from updater_core import (
    MAGIC_V2,
    archive_records,
    entry_record,
    extract,
    parse_stream,
    payload,
    rebuild,
    require,
    write_json,
)


def content(
    path: str, data: bytes, mimetype: str, title: str, fronts: list[int]
) -> tuple[dict[str, Any], bytes]:
    return {
        "path": path,
        "title": title,
        "group": "user" if path.startswith("C/") else "metadata",
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "mimetype": mimetype,
        "front_positions": fronts,
    }, data


def write(path: Path, records: dict[str, tuple[dict[str, Any], bytes]]) -> None:
    with path.open("xb") as output:
        output.write(MAGIC_V2)
        write_json(output, {"version": 2, "main_entry": "W/mainPage", "entry_count": len(records)})
        for key in sorted(records):
            record, data = records[key]
            write_json(output, record)
            output.write(data)
        output.flush()
        os.fsync(output.fileno())


def small(source: Path, output: Path) -> None:
    archive, entries, keys, _ = archive_records(source)
    metadata: dict[str, tuple[dict[str, Any], bytes]] = {}
    for i, key in enumerate(keys):
        if key.startswith("M/") and key != "M/Counter":
            record, data = entry_record(archive, entries, keys, i)
            metadata[key] = ({**record, "front_positions": []}, data)
    for generation in range(3):
        records = dict(metadata)
        records["M/Description"] = content(
            "M/Description",
            f"Offkeep fixture {generation}".encode(),
            "text/plain",
            "Description",
            [],
        )
        for index, name in enumerate(
            ("Chemistry", "keep", "deleted" if generation == 0 else "added")
        ):
            body = (
                f"<html><head><title>{name}</title></head><body><h1>{name}</h1>"
                f"chemistry generation {generation} atoms and molecules</body></html>"
            ).encode()
            records[f"C/{name}"] = content(f"C/{name}", body, "text/html", name, [index])
        records["C/alias"] = (
            {
                "path": "C/alias",
                "title": "alias",
                "group": "user",
                "redirect": "C/Chemistry",
                "front_positions": [],
            },
            b"",
        )
        records["C/changing-redirect"] = (
            {
                "path": "C/changing-redirect",
                "title": "changing-redirect",
                "group": "user",
                "redirect": "C/keep" if generation == 0 else "C/Chemistry",
                "front_positions": [],
            },
            b"",
        )
        records["W/mainPage"] = (
            {
                "path": "W/mainPage",
                "title": "mainPage",
                "group": "other",
                "redirect": "C/Chemistry",
                "front_positions": [],
            },
            b"",
        )
        stream = output / f"{generation}.stream"
        write(stream, records)
        rebuild(stream, output / f"{generation}.zim")
        stream.unlink()


def followup(source: Path, output: Path) -> None:
    stream = output / "source.stream"
    extract(source, stream, 2)
    header, records = parse_stream(stream)
    changed = output / "changed.stream"
    with changed.open("xb") as handle:
        handle.write(MAGIC_V2)
        write_json(handle, header)
        for key, record in records.items():
            record = {k: v for k, v in record.items() if k != "offset"}
            data = payload(stream, records[key]) if "bytes" in record else b""
            if key == "C/Chemistry":
                data += b"\n<!-- controlled next-generation content edit -->\n"
            elif key == "M/Description":
                data += b" (controlled follow-up)"
            if "bytes" in record:
                record.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
            write_json(handle, record)
            handle.write(data)
    stream.unlink()
    rebuild(changed, output / "followup.zim")
    changed.unlink()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["small", "followup"])
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    require(Path("/etc/offkeep-lab-vm").exists(), "Requires lab VM")
    args.output.mkdir(parents=True, exist_ok=False)
    (small if args.mode == "small" else followup)(args.source, args.output)


if __name__ == "__main__":
    main()
