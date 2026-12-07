"""Build `planted.zim` from `cases.json`.

Usage: python fixtures/planted-site/build.py --out <dir>
Writes <dir>/planted.zim and <dir>/planted.sha256.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import struct
import zlib
from pathlib import Path

from offkeep_lab.planted import Case, Planted, load

HERE = Path(__file__).resolve().parent
ZIM_NAME = "planted"
TARGET_PAGE = "target-page"
REDIRECT_PATH = "old-name"
INCLUDED_PDF = "docs/included.pdf"
MAIN_PAGE = "index"
INTERNAL_IMAGE = "assets/photo.png"
INTERNAL_STYLESHEET = "assets/style.css"
HTML_MIME = "text/html"
PDF_MIME = "application/pdf"
PNG_MIME = "image/png"
CSS_MIME = "text/css"
ILLUSTRATION_SIZE = 48


def png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    """A plain single-colour PNG."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    row = b"\x00" + bytes(rgb) * width
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(row * height))
        + chunk(b"IEND", b"")
    )


def pdf(text: str) -> bytes:
    """A minimal one-page PDF with one line of text."""
    stream = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


def page(title: str, body: str) -> str:
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        f"<title>{html.escape(title)}</title></head>\n"
        f"<body><h1>{html.escape(title)}</h1>\n{body}\n</body></html>\n"
    )


def css_image_path(case: Case) -> str:
    """The archive path of the style sheet that loads the target of a `css-image` case."""
    return f"assets/{case.id}.css"


def script_link(case: Case) -> str:
    """A script that adds the link. The page file holds no link element."""
    values = {"id": case.id, "target": case.target, "text": case.text}
    case_id, target, text = (json.dumps(values[key]) for key in ("id", "target", "text"))
    return (
        f'<p id="slot"></p>\n<script>\n'
        f'const link = document.createElement("a");\n'
        f"link.dataset.case = {case_id};\nlink.href = {target};\nlink.textContent = {text};\n"
        f'document.getElementById("slot").append(link);\n</script>'
    )


def case_element(case: Case) -> str:
    """The one element under test. `data-case` lets the scoring code find it."""
    target, text = html.escape(case.target, quote=True), html.escape(case.text)
    mark = f'data-case="{case.id}"'
    if case.element == "script-link":
        return script_link(case)
    if case.element == "image":
        return f'<p><img {mark} src="{target}" alt="{text}"></p>'
    if case.element == "stylesheet":
        return f'<link {mark} rel="stylesheet" href="{target}">\n<p>{text}</p>'
    if case.element == "script":
        return f'<script {mark} src="{target}"></script>\n<p>{text}</p>'
    if case.element == "iframe":
        return f'<iframe {mark} src="{target}" title="{text}"></iframe>'
    if case.element == "media":
        return f'<video {mark} controls src="{target}"></video>\n<p>{text}</p>'
    if case.element == "css-image":
        sheet = html.escape(css_image_path(case), quote=True)
        return f'<link rel="stylesheet" href="{sheet}">\n<p {mark} class="planted">{text}</p>'
    return f'<p><a {mark} href="{target}">{text}</a></p>'


def case_page(case: Case) -> str:
    # Case pages sit at the archive root; the included PDF sits one folder down.
    return page(f"Case: {case.id}", case_element(case))


def index_page(planted: Planted) -> str:
    items = "\n".join(
        f'<li><a href="{case.page}">{html.escape(case.id)}</a></li>' for case in planted.cases
    )
    return page("Planted site", f"<ul>\n{items}\n</ul>")


def html_entries(planted: Planted) -> dict[str, tuple[str, str]]:
    """Archive path -> (title, HTML) for each HTML entry."""
    entries = {
        MAIN_PAGE: ("Planted site", index_page(planted)),
        TARGET_PAGE: (
            "Target page",
            page("Target page", "<p>This page is in the archive.</p>"),
        ),
    }
    for case in planted.cases:
        entries[case.page] = (f"Case: {case.id}", case_page(case))
    return entries


def asset_entries(planted: Planted) -> dict[str, tuple[str, bytes]]:
    """Archive path -> (MIME type, content) for each entry that is not an HTML page."""
    entries = {
        INCLUDED_PDF: (PDF_MIME, pdf("Included")),
        INTERNAL_IMAGE: (PNG_MIME, png(64, 64, (60, 140, 90))),
        INTERNAL_STYLESHEET: (CSS_MIME, b"body { font-family: sans-serif; }\n"),
    }
    for case in planted.cases:
        if case.element == "css-image":
            rule = f'.planted {{ min-height: 64px; background-image: url("{case.target}"); }}\n'
            entries[css_image_path(case)] = (CSS_MIME, rule.encode("utf-8"))
    return entries


def write_zim(planted: Planted, path: Path) -> None:
    from libzim.writer import Creator, Hint, Item, StringProvider

    class Entry(Item):
        def __init__(self, entry_path: str, title: str, mimetype: str, content: bytes) -> None:
            super().__init__()
            self._path, self._title, self._mimetype, self._content = (
                entry_path,
                title,
                mimetype,
                content,
            )

        def get_path(self) -> str:
            return self._path

        def get_title(self) -> str:
            return self._title

        def get_mimetype(self) -> str:
            return self._mimetype

        def get_contentprovider(self) -> StringProvider:
            return StringProvider(self._content)

        def get_hints(self) -> dict[Hint, int]:
            return {Hint.FRONT_ARTICLE: int(self._mimetype == HTML_MIME)}

    path.unlink(missing_ok=True)
    with Creator(path).config_indexing(True, "eng") as creator:
        creator.set_mainpath(MAIN_PAGE)
        for entry_path, (title, content) in html_entries(planted).items():
            creator.add_item(Entry(entry_path, title, HTML_MIME, content.encode("utf-8")))
        for entry_path, (mimetype, content) in asset_entries(planted).items():
            creator.add_item(Entry(entry_path, entry_path, mimetype, content))
        creator.add_redirection(REDIRECT_PATH, "Old name", TARGET_PAGE, {Hint.FRONT_ARTICLE: 1})
        creator.add_illustration(
            png(ILLUSTRATION_SIZE, ILLUSTRATION_SIZE, (40, 90, 160)), ILLUSTRATION_SIZE
        )
        metadata = {
            "Name": ZIM_NAME,
            "Title": "Planted site",
            "Description": "Controlled archive with known offline failures",
            "Language": "eng",
            "Creator": "offkeep-lab",
            "Publisher": "offkeep-lab",
            "Date": "2026-12-04",
        }
        for key, value in metadata.items():
            creator.add_metadata(key, value)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cases", type=Path, default=HERE / "cases.json")
    args = parser.parse_args()
    planted = load(args.cases)
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    zim = out / f"{ZIM_NAME}.zim"
    write_zim(planted, zim)
    digest = hashlib.sha256(zim.read_bytes()).hexdigest()
    (out / f"{ZIM_NAME}.sha256").write_text(f"{digest}  {zim.name}\n", encoding="utf-8")
    print(f"{zim} {zim.stat().st_size} bytes sha256={digest}")


if __name__ == "__main__":
    main()
