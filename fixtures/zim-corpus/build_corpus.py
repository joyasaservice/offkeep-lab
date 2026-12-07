# /// script
# requires-python = ">=3.13"
# dependencies = ["libzim==4.1.0"]
# ///
"""Build the ZIM corpus of the `analytics` experiment from 3 Wikipedia ZIM files of Kiwix.

Run this in the lab VM, in the checkout, while the VM is connected. It downloads each source once:
    uv run --locked --script fixtures/zim-corpus/build_corpus.py

The output goes to lab/state/fixtures/zim-corpus/, which Git ignores. manifest.json records each
sampled article, each duplicate and the SHA-256 of each ZIM.
"""

from __future__ import annotations

import hashlib
import html
import json
import random
import re
import struct
import urllib.request
import zlib
from dataclasses import dataclass
from pathlib import Path

from libzim.reader import Archive  # type: ignore[import-untyped]
from libzim.writer import Creator, Hint, Item, StringProvider  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parents[2]
SOURCES = ROOT / "lab" / "state" / "fixtures" / "zim-sources"
OUT = ROOT / "lab" / "state" / "fixtures" / "zim-corpus"
BASE_URL = "https://download.kiwix.org/zim/wikipedia/"
SEED = 2026_11_22

# Pinned sources: Kiwix's published SHA-256 (download.kiwix.org/zim/wikipedia/<name>.zim.sha256).
SOURCE_ZIMS = {
    "en": (
        "wikipedia_en_chemistry_nopic_2026-10.zim",
        "ac8efd8737b47de9c2dc0dd1d04e8bac70587ea885423b3a22715c6355d1122b",
    ),
    "fr": (
        "wikipedia_fr_chemistry_nopic_2026-10.zim",
        "57d8a0f864b1e20a6d51f1f4017a0d4af792feef3a6507ac436adcb35ac10ac3",
    ),
    "sw": (
        "wikipedia_sw_all_nopic_2026-10.zim",
        "b98da3fe9f73f17b75807cfed2a4d6432088fbebcb2fa3d266f066bf17f4c4bf",
    ),
}
CORPUS = {
    "en": {
        "name": "corpus_en",
        "lang": "eng",
        "count": 400,
        "title": "Offkeep corpus (English)",
    },
    "fr": {
        "name": "corpus_fr",
        "lang": "fra",
        "count": 300,
        "title": "Offkeep corpus (français)",
    },
    "sw": {
        "name": "corpus_sw",
        "lang": "swa",
        "count": 300,
        "title": "Offkeep corpus (Kiswahili)",
    },
}
MIN_TEXT_CHARS = 1500  # articles with a real body, so body-word queries are meaningful
CROSS_ZIM_DUPLICATES = 20  # English articles also placed in corpus_fr
NEAR_DUPLICATES = 20  # copies inside corpus_en with the same body and a different title


@dataclass
class Article:
    path: str
    title: str
    html: str
    text_chars: int


class HtmlItem(Item):  # type: ignore[misc]
    def __init__(self, path: str, title: str, content: str, front: bool = True) -> None:
        super().__init__()
        self.path, self.title, self.content, self.front = path, title, content, front

    def get_path(self) -> str:
        return self.path

    def get_title(self) -> str:
        return self.title

    def get_mimetype(self) -> str:
        return "text/html"

    def get_contentprovider(self) -> StringProvider:
        return StringProvider(self.content)

    def get_hints(self) -> dict[object, int]:
        return {Hint.FRONT_ARTICLE: self.front}


class BytesItem(Item):  # type: ignore[misc]
    def __init__(self, path: str, mimetype: str, content: bytes) -> None:
        super().__init__()
        self.path, self.mimetype, self.content = path, mimetype, content

    def get_path(self) -> str:
        return self.path

    def get_title(self) -> str:
        return ""

    def get_mimetype(self) -> str:
        return self.mimetype

    def get_contentprovider(self) -> StringProvider:
        return StringProvider(self.content)

    def get_hints(self) -> dict[object, int]:
        return {Hint.FRONT_ARTICLE: False, Hint.COMPRESS: self.mimetype.startswith("text/")}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(name: str, expected: str) -> Path:
    SOURCES.mkdir(parents=True, exist_ok=True)
    target = SOURCES / name
    if not target.exists() or sha256(target) != expected:
        print(f"downloading {name}", flush=True)
        urllib.request.urlretrieve(BASE_URL + name, target.with_suffix(".part"))
        target.with_suffix(".part").rename(target)
    actual = sha256(target)
    if actual != expected:
        raise SystemExit(f"checksum mismatch for {name}: {actual}")
    return target


def visible_text_chars(page: str) -> int:
    body = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", page)
    return len(" ".join(html.unescape(re.sub(r"<[^>]+>", " ", body)).split()))


def internal(mimetype: str, path: str) -> bool:
    """The source archive's own machinery, never copied: its search indexes (Xapian), listings,
    and old-layout metadata namespaces. libzim builds fresh ones for the corpus ZIM."""
    return mimetype.startswith("application/octet-stream+") or path.startswith(("M/", "W/", "X/"))


def entries(archive: Archive) -> list[object]:
    # User entries only: internal ones (metadata, listings, search indexes) have IDs from
    # entry_count up to all_entry_count, with no namespace prefix on their paths.
    return [archive.get_entry_by_id(i) for i in range(archive.entry_count)]


def read_source(
    archive: Archive,
) -> tuple[list[Article], list[tuple[str, str, str]], list[BytesItem]]:
    """Articles (HTML front pages), redirects (path, title, target) and non-HTML assets."""
    articles: list[Article] = []
    redirects: list[tuple[str, str, str]] = []
    assets: list[BytesItem] = []
    main = archive.main_entry.get_item().path if archive.has_main_entry else ""
    for entry in entries(archive):
        path: str = entry.path
        if entry.is_redirect:
            redirects.append((path, entry.title, entry.get_redirect_entry().path))
            continue
        item = entry.get_item()
        mimetype: str = item.mimetype
        if mimetype.startswith("text/html"):
            if path == main or path.startswith(("-/", "_")):
                continue
            page = bytes(item.content).decode("utf-8", "replace")
            articles.append(Article(path, entry.title, page, visible_text_chars(page)))
        elif not mimetype.startswith("image/") and not internal(mimetype, path):
            assets.append(BytesItem(path, mimetype, bytes(item.content)))
    return articles, redirects, assets


def png_48() -> bytes:
    """A plain 48x48 PNG illustration (required ZIM metadata)."""
    raw = b"".join(b"\x00" + bytes((76, 122, 31, 255)) * 48 for _ in range(48))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    header = struct.pack(">IIBBBBB", 48, 48, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def home_page(title: str, articles: list[Article]) -> str:
    """A plain home page: title, description and article count. It deliberately does not list every
    article title, which would make it match almost any title search (Kiwix indexes it too)."""
    escaped = html.escape(title)
    head = f"<head><meta charset='utf-8'><title>{escaped}</title></head>"
    about = f"Offline Lab search and analytics corpus: {len(articles)} articles."
    body = f"<h1>{escaped}</h1><p>{about}</p>"
    return f"<!doctype html><html>{head}<body>{body}</body></html>"


def retitle(page: str, title: str) -> str:
    """Same body, different title: replace the <title> and the first <h1>."""
    page = re.sub(r"(?is)<title>.*?</title>", f"<title>{html.escape(title)}</title>", page, count=1)
    return re.sub(
        r"(?is)(<h1[^>]*>).*?(</h1>)",
        lambda m: m.group(1) + html.escape(title) + m.group(2),
        page,
        count=1,
    )


def write_zim(
    path: Path,
    spec: dict[str, object],
    articles: list[Article],
    redirects: list[tuple[str, str, str]],
    assets: list[BytesItem],
    indexed: bool,
) -> dict[str, object]:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    creator = Creator(str(path)).config_indexing(indexed, str(spec["lang"]))
    with creator:
        creator.set_mainpath("index")
        for article in articles:
            creator.add_item(HtmlItem(article.path, article.title, article.html))
        for asset in assets:
            creator.add_item(asset)
        creator.add_item(
            HtmlItem(
                "index", str(spec["title"]), home_page(str(spec["title"]), articles), front=False
            )
        )
        present = {a.path for a in articles}
        # One redirect per path: corpus_fr draws on both the French and English sources, which
        # can share an alternative title (e.g. a CAS registry number). The first one wins.
        unique: dict[str, tuple[str, str, str]] = {}
        for p, t, target in redirects:
            if target in present and p not in present and p not in unique:
                unique[p] = (p, t, target)
        kept = list(unique.values())
        for source_path, title, target in kept:
            creator.add_redirection(source_path, title, target, {Hint.FRONT_ARTICLE: False})
        creator.add_illustration(png_48(), 48)
        for key, value in (
            ("Name", spec["name"]),
            ("Title", spec["title"]),
            ("Language", spec["lang"]),
            ("Creator", "Wikipedia contributors"),
            ("Publisher", "offkeep-lab"),
            ("Date", "2026-11-22"),
            ("Description", "Offline Lab search and analytics corpus"),
            ("License", "CC BY-SA 4.0"),
        ):
            creator.add_metadata(key, str(value))
    return {
        "file": path.name,
        "bytes": path.stat().st_size,
        "sha256": sha256(path),
        "articles": len(articles),
        "redirects": len(kept),
        "indexed": indexed,
    }


def main() -> None:
    rng = random.Random(SEED)
    manifest: dict[str, object] = {
        "seed": SEED,
        "sources": {},
        "zims": {},
        "articles": {},
        "duplicates": {},
    }
    chosen: dict[str, list[Article]] = {}
    source_redirects: dict[str, list[tuple[str, str, str]]] = {}
    source_assets: dict[str, list[BytesItem]] = {}
    for key, (name, digest) in SOURCE_ZIMS.items():
        archive = Archive(str(download(name, digest)))
        articles, redirects, assets = read_source(archive)
        eligible = sorted(
            (a for a in articles if a.text_chars >= MIN_TEXT_CHARS), key=lambda a: a.path
        )
        chosen[key] = rng.sample(eligible, int(CORPUS[key]["count"]))
        source_redirects[key], source_assets[key] = redirects, assets
        manifest["sources"][key] = {
            "file": name,
            "sha256": digest,
            "html_articles": len(articles),  # type: ignore[index]
            "eligible": len(eligible),
            "redirects": len(redirects),
            "assets": len(assets),
        }
        print(
            f"{key}: {len(articles)} articles, {len(eligible)} eligible,"
            f" {len(redirects)} redirects",
            flush=True,
        )

    # Planted duplicates: copies in a second ZIM, and copies with a different title.
    english = list(chosen["en"])
    cross = rng.sample(english, CROSS_ZIM_DUPLICATES)
    near_sources = rng.sample([a for a in english if a not in cross], NEAR_DUPLICATES)
    near = [
        Article(
            f"{a.path}_overview",
            f"{a.title} (overview)",
            retitle(a.html, f"{a.title} (overview)"),
            a.text_chars,
        )
        for a in near_sources
    ]
    french = list(chosen["fr"]) + cross
    manifest["duplicates"] = {  # type: ignore[assignment]
        "cross_zim_en_in_fr": [a.path for a in cross],
        "near_duplicates_in_en": {n.path: s.path for n, s in zip(near, near_sources, strict=True)},
    }

    builds = {"en": english + near, "fr": french, "sw": list(chosen["sw"])}
    for key, articles in builds.items():
        spec = CORPUS[key]
        assets = source_assets[key] + (source_assets["en"] if key == "fr" else [])
        unique_assets = list({a.path: a for a in assets}.values())
        manifest["zims"][spec["name"]] = write_zim(  # type: ignore[index]
            OUT / f"{spec['name']}.zim",
            spec,
            articles,
            source_redirects[key] + (source_redirects["en"] if key == "fr" else []),
            unique_assets,
            True,
        )
        manifest["articles"][spec["name"]] = [  # type: ignore[index]
            {"path": a.path, "title": a.title, "text_chars": a.text_chars} for a in articles
        ]

    (OUT / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", "utf-8"
    )
    for name, info in manifest["zims"].items():  # type: ignore[union-attr]
        print(
            f"{name}: {info['articles']} articles, {info['redirects']} redirects,"
            f" {info['bytes']} bytes"
        )


if __name__ == "__main__":
    main()
