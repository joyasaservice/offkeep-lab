"""Measure a ZIM file's on-disk layout (standard library only, never decompresses).

    python3 experiments/updates/zimlayout.py path/to/file.zim > layout.json
    python3 experiments/updates/zimlayout.py --clusters-only path/to/file.zim   # fast: no entries

Reports what the patch design depends on: how many clusters there are and how large, which are
compressed, which MIME types dominate the bytes, how many entries share a compressed cluster
(the amplification of a one-article change), the size of each table, and the size of the
search and title indexes.

Format facts follow libzim (research.md, "ZIM format"). Cluster sizes are measured as the gap to
the next known section start; that holds for libzim's writer layout. Tests check this reader
against synthzim.py only: compare its output with libzim (zimdump, python-libzim) on one real
file before trusting it. Reading every entry of a full Wikipedia ZIM takes tens of minutes.
"""

import argparse
import array
import bisect
import hashlib
import itertools
import json
import math
import statistics
import struct
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

HEADER = struct.Struct("<IHH16sIIQQQQIIQ")
MAGIC = 0x044D495A
NO_POS = 0xFFFFFFFFFFFFFFFF
REDIRECT = 0xFFFF
NO_CONTENT = {0xFFFE, 0xFFFD}  # legacy link-target and deleted entries: no cluster reference
COMPRESSION = {0: "none", 1: "none", 4: "lzma", 5: "zstd"}
EXTENDED = 0x10
INDEX_NAMESPACES = {"X", "Z"}  # current indexes and listings; legacy full-text index


class ZimFormatError(ValueError):
    pass


@dataclass(frozen=True)
class Header:
    major: int
    minor: int
    uuid: str
    entry_count: int
    cluster_count: int
    path_ptr_pos: int
    title_ptr_pos: int
    cluster_ptr_pos: int
    mime_list_pos: int
    main_page: int
    layout_page: int
    checksum_pos: int


@dataclass(frozen=True)
class Dirent:
    mimetype: int
    namespace: str
    cluster: int | None
    blob: int | None
    redirect: int | None
    path: str
    title: str
    size: int


@dataclass(frozen=True)
class Cluster:
    offset: int
    stored_bytes: int
    compression: str
    blob_sizes: tuple[int, ...] | None  # known for uncompressed clusters only


def read_header(f: BinaryIO) -> Header:
    f.seek(0)
    raw = f.read(HEADER.size)
    if len(raw) < HEADER.size:
        raise ZimFormatError("file shorter than a ZIM header")
    fields = HEADER.unpack(raw)
    if fields[0] != MAGIC:
        raise ZimFormatError("not a ZIM file (bad magic number)")
    return Header(fields[1], fields[2], fields[3].hex(), *fields[4:])


def read_mime_list(f: BinaryIO, pos: int) -> tuple[list[str], int]:
    """Return the MIME types and the byte size of the list (NUL-separated, ends with "")."""
    f.seek(pos)
    data = b""
    while True:
        if data.startswith(b"\0"):
            return [], 1
        end = data.find(b"\0\0")
        if end >= 0:
            return [m.decode() for m in data[:end].split(b"\0")], end + 2
        chunk = f.read(4096)
        if not chunk:
            raise ZimFormatError("unterminated MIME list")
        data += chunk


def read_u64_table(f: BinaryIO, pos: int, count: int) -> array.array[int]:
    f.seek(pos)
    table = array.array("Q")
    table.frombytes(f.read(8 * count))
    if len(table) != count:
        raise ZimFormatError("pointer table runs past the end of the file")
    if sys.byteorder == "big":
        table.byteswap()
    return table


def read_dirent(f: BinaryIO, pos: int) -> Dirent:
    f.seek(pos)
    data = f.read(512)
    mimetype, extra_len, namespace, _revision = struct.unpack_from("<HBcI", data)
    if mimetype == REDIRECT:
        (redirect,) = struct.unpack_from("<I", data, 8)
        cluster = blob = None
        cursor = 12
    elif mimetype in NO_CONTENT:
        cluster = blob = redirect = None
        cursor = 8
    else:
        cluster, blob = struct.unpack_from("<II", data, 8)
        redirect = None
        cursor = 16
    while data.count(b"\0", cursor) < 2:
        more = f.read(4096)
        if not more:
            raise ZimFormatError(f"unterminated entry record at {pos}")
        data += more
    path_end = data.index(b"\0", cursor)
    title_end = data.index(b"\0", path_end + 1)
    return Dirent(
        mimetype,
        namespace.decode("latin-1"),
        cluster,
        blob,
        redirect,
        data[cursor:path_end].decode(errors="replace"),
        data[path_end + 1 : title_end].decode(errors="replace"),
        title_end + 1 + extra_len,
    )


def read_cluster(f: BinaryIO, offset: int, stored_bytes: int) -> Cluster:
    f.seek(offset)
    info = f.read(1)
    if not info:
        raise ZimFormatError(f"cluster at {offset} is past the end of the file")
    compression = COMPRESSION.get(info[0] & 0x0F, f"unknown-{info[0] & 0x0F}")
    if compression != "none":
        return Cluster(offset, stored_bytes, compression, None)
    width = 8 if info[0] & EXTENDED else 4
    fmt = "<Q" if width == 8 else "<I"
    (table_size,) = struct.unpack(fmt, f.read(width))
    count = table_size // width
    offsets = (table_size, *struct.unpack(f"<{count - 1}{fmt[1]}", f.read(width * (count - 1))))
    sizes = tuple(b - a for a, b in itertools.pairwise(offsets))
    return Cluster(offset, stored_bytes, compression, sizes)


def verify_checksum(path: Path) -> bool:
    """Compare the trailing MD5 with the MD5 of every byte before it (reads the whole file)."""
    with path.open("rb") as f:
        header = read_header(f)
        digest = hashlib.md5()
        remaining = header.checksum_pos
        f.seek(0)
        while remaining:
            chunk = f.read(min(remaining, 1 << 20))
            if not chunk:
                return False
            digest.update(chunk)
            remaining -= len(chunk)
        return f.read(16) == digest.digest()


def distribution(values: list[int]) -> dict[str, int | float]:
    if not values:
        return {"count": 0}
    ordered = sorted(values)

    def rank(q: float) -> int:  # nearest-rank quantile, as in the rest of the lab
        return ordered[max(0, math.ceil(len(ordered) * q) - 1)]

    return {
        "count": len(ordered),
        "total": sum(ordered),
        "min": ordered[0],
        "p50": rank(0.5),
        "p90": rank(0.9),
        "max": ordered[-1],
        "mean": round(statistics.fmean(ordered), 1),
    }


def measure(path: Path, read_entries: bool = True) -> dict[str, object]:
    with path.open("rb", buffering=1 << 20) as f:
        header = read_header(f)
        file_size = path.stat().st_size
        if file_size != header.checksum_pos + 16:
            raise ZimFormatError("file size is not checksumPos + 16")
        mimetypes, mime_list_bytes = read_mime_list(f, header.mime_list_pos)
        cluster_ptrs = read_u64_table(f, header.cluster_ptr_pos, header.cluster_count)
        entry_ptrs = read_u64_table(f, header.path_ptr_pos, header.entry_count)

        dirent_start = min(entry_ptrs) if len(entry_ptrs) else header.checksum_pos
        starts = {
            header.mime_list_pos,
            header.path_ptr_pos,
            header.cluster_ptr_pos,
            header.checksum_pos,
            dirent_start,
            *cluster_ptrs,
        }
        if header.title_ptr_pos != NO_POS:
            starts.add(header.title_ptr_pos)
        boundaries = sorted(starts)

        clusters: list[Cluster] = []
        for offset in cluster_ptrs:
            end = boundaries[bisect.bisect_right(boundaries, offset)]
            clusters.append(read_cluster(f, offset, end - offset))

        sections: dict[str, int] = {
            "header": HEADER.size,
            "mime_list": mime_list_bytes,
            "path_pointer_table": 8 * header.entry_count,
            "title_pointer_table": 0 if header.title_ptr_pos == NO_POS else 4 * header.entry_count,
            "cluster_pointer_table": 8 * header.cluster_count,
            "checksum": 16,
        }
        report: dict[str, object] = {
            "file": path.name,
            "file_bytes": file_size,
            "version": f"{header.major}.{header.minor}",
            "uuid": header.uuid,
            "entry_count": header.entry_count,
            "cluster_count": header.cluster_count,
            "mimetypes": mimetypes,
            "sections": sections,
        }
        by_compression: dict[str, list[int]] = {}
        for cluster in clusters:
            by_compression.setdefault(cluster.compression, []).append(cluster.stored_bytes)
        report["clusters_by_compression"] = {k: distribution(v) for k, v in by_compression.items()}
        if not read_entries:
            return report

        namespaces: Counter[str] = Counter()
        redirects = 0
        dirent_end = dirent_start
        mimes_per_cluster: list[Counter[int]] = [Counter() for _ in clusters]
        indexes: list[dict[str, object]] = []
        for offset in entry_ptrs:
            dirent = read_dirent(f, offset)
            dirent_end = max(dirent_end, offset + dirent.size)
            namespaces[dirent.namespace] += 1
            if dirent.redirect is not None:
                redirects += 1
                continue
            if dirent.cluster is None or dirent.blob is None:
                continue
            if dirent.cluster >= len(clusters):
                raise ZimFormatError(f"entry {dirent.path} names missing cluster {dirent.cluster}")
            mimes_per_cluster[dirent.cluster][dirent.mimetype] += 1
            if dirent.namespace in INDEX_NAMESPACES:
                cluster = clusters[dirent.cluster]
                sizes = cluster.blob_sizes
                indexes.append(
                    {
                        "entry": f"{dirent.namespace}/{dirent.path}",
                        "cluster": dirent.cluster,
                        "compression": cluster.compression,
                        "bytes": sizes[dirent.blob] if sizes else None,
                        "cluster_stored_bytes": cluster.stored_bytes,
                    }
                )

    bytes_by_mime: Counter[str] = Counter()
    entries_per_compressed_cluster: list[int] = []
    for cluster, mimes in zip(clusters, mimes_per_cluster, strict=True):
        if mimes:
            dominant = mimetypes[mimes.most_common(1)[0][0]]
            bytes_by_mime[dominant] += cluster.stored_bytes
        if cluster.compression != "none":
            entries_per_compressed_cluster.append(sum(mimes.values()))
    sections["entry_records"] = dirent_end - dirent_start
    report["entries_by_namespace"] = dict(namespaces)
    report["redirects"] = redirects
    report["stored_bytes_by_dominant_mimetype"] = dict(bytes_by_mime.most_common())
    report["entries_per_compressed_cluster"] = distribution(entries_per_compressed_cluster)
    report["index_entries"] = indexes
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("zim", type=Path)
    parser.add_argument("--clusters-only", action="store_true", help="skip reading entries")
    parser.add_argument("--verify-checksum", action="store_true", help="also check the MD5")
    args = parser.parse_args(argv)
    report = measure(args.zim, read_entries=not args.clusters_only)
    if args.verify_checksum:
        report["checksum_ok"] = verify_checksum(args.zim)
    json.dump(report, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
