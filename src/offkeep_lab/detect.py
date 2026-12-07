"""Logic of the `detect` experiment that needs no browser: item keys, the 2 methods that read
the archive file, and the scores."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import quote, unquote, urljoin, urlsplit

from offkeep_lab.planted import Case, Planted

Klass = Literal["missing", "needs-internet"]
Key = tuple[str, str]
"""(page, target). An external target starts with `//`. An internal target is an archive path."""

_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_HTTP_URL = re.compile(r"https?://[^\s\"'<>\\]+")


@dataclass(frozen=True, order=True)
class Finding:
    """One report of a method: `target` does not open offline from `page`."""

    page: str
    target: str
    klass: Klass

    @property
    def key(self) -> Key:
        return (self.page, self.target)


def external_key(url: str) -> str:
    """`//host/path?query`. The scheme and the fragment do not identify a target."""
    parts = urlsplit(url if not url.startswith("//") else f"http:{url}")
    query = f"?{parts.query}" if parts.query else ""
    return f"//{parts.netloc.lower()}{parts.path or '/'}{query}"


def is_external(target: str) -> bool:
    return target.startswith("//")


def klass_of(target: str) -> Klass:
    return "needs-internet" if is_external(target) else "missing"


def group_of(target: str) -> Literal["pdf", "other"]:
    path = urlsplit(f"http:{target}" if is_external(target) else target).path
    return "pdf" if path.lower().endswith(".pdf") else "other"


def file_key(raw: str, page: str) -> str | None:
    """The target of an address as the archive file holds it, on the page `page`."""
    raw = raw.strip()
    if raw.startswith(("http://", "https://", "//")):
        return external_key(raw)
    if not raw or raw.startswith("#") or _SCHEME.match(raw):
        return None
    resolved = urlsplit(urljoin(f"http://archive/{quote(page)}", raw))
    return unquote(resolved.path[1:])


def browser_key(url: str, book_url: str) -> str | None:
    """The target of an absolute address from the browser. `book_url` ends with `/`."""
    if url.startswith(book_url):
        return unquote(re.split(r"[?#]", url[len(book_url) :], maxsplit=1)[0])
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return None
    if parts.netloc == urlsplit(book_url).netloc:
        # The same server, outside the archive.
        return unquote(parts.path)
    return external_key(url)


def _address(match: str) -> str:
    """An address from the text of a page, with no HTML escape and no sentence punctuation."""
    address = html.unescape(match).rstrip(".,;")
    return address if "(" in address else address.rstrip(")")


def scan_links(page: str, text: str) -> list[Finding]:
    """The link scan: each `http` or `https` address in the text of one HTML entry."""
    targets = {external_key(_address(match)) for match in _HTTP_URL.findall(text)}
    return [Finding(page, target, "needs-internet") for target in sorted(targets)]


def parse_zimcheck(report: dict[str, Any]) -> tuple[list[Finding], list[dict[str, str]]]:
    """The validator: the findings of `zimcheck --json`, and its other log lines."""
    findings: set[Finding] = set()
    other: list[dict[str, str]] = []
    for log in report.get("logs", []):
        check, page = str(log.get("check")), str(log.get("path", ""))
        if check == "url_external":
            target = file_key(str(log["link"]), page)
            if target:
                findings.add(Finding(page, target, klass_of(target)))
        elif check == "url_internal":
            findings.add(Finding(page, str(log["normalized_link"]), "missing"))
        else:
            other.append({key: str(log.get(key, "")) for key in ("check", "level", "message")})
    return sorted(findings), other


@dataclass(frozen=True)
class Score:
    found: int
    missed: int
    false_alarms: int

    @property
    def answer(self) -> Literal["finds-all", "finds-some", "finds-none"]:
        if self.found == 0:
            return "finds-none"
        return "finds-some" if self.missed else "finds-all"


def score(reference: set[Key], reported: set[Key]) -> Score:
    """Exact match of the reports of one method against the items that do not open offline."""
    return Score(
        found=len(reference & reported),
        missed=len(reference - reported),
        false_alarms=len(reported - reference),
    )


def planted_reference(planted: Planted) -> dict[Key, Case]:
    """The defects of `planted.zim`, by key."""
    reference: dict[Key, Case] = {}
    for case in planted.cases:
        target = file_key(case.target, case.page)
        if case.defect and target is not None:
            reference[(case.page, target)] = case
    return reference
