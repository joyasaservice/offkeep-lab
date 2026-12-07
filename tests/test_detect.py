"""Checks of the `detect` logic that needs no browser. No lab."""

from pathlib import Path

from offkeep_lab.detect import (
    Finding,
    browser_key,
    file_key,
    group_of,
    klass_of,
    parse_zimcheck,
    planted_reference,
    scan_links,
    score,
)
from offkeep_lab.planted import load

ROOT = Path(__file__).resolve().parents[1]
BOOK = "http://127.0.0.1:8090/content/planted/"


def test_file_and_browser_give_the_same_key() -> None:
    # The scheme does not matter: the browser adds `http:` to an address with no scheme.
    assert file_key("//external.example/a.pdf", "p") == "//external.example/a.pdf"
    assert browser_key("http://external.example/a.pdf", BOOK) == "//external.example/a.pdf"
    assert browser_key("https://External.Example/a.pdf#page=2", BOOK) == "//external.example/a.pdf"
    # The browser adds `/` to an address that has only a host.
    assert file_key("https://external.example", "p") == "//external.example/"
    assert browser_key("https://external.example/", BOOK) == "//external.example/"
    # An internal target is the archive path, relative to the page.
    assert file_key("../assets/x.png", "docs/page") == "assets/x.png"
    assert file_key("A%20page#top", "index") == "A page"
    assert browser_key(BOOK + "A%20page?x=1#top", BOOK) == "A page"
    # Not a target: another scheme, or an anchor on the same page.
    assert file_key("mailto:a@b.example", "p") is None
    assert file_key("#top", "p") is None
    assert browser_key("javascript:void(0)", BOOK) is None
    # The same server, outside the archive.
    assert browser_key("http://127.0.0.1:8090/skin/x.js", BOOK) == "/skin/x.js"


def test_class_and_group_come_from_the_target() -> None:
    assert klass_of("//external.example/a.pdf") == "needs-internet"
    assert klass_of("not-in-archive") == "missing"
    assert group_of("//external.example/Paper.PDF?download=1") == "pdf"
    assert group_of("//external.example/page.html") == "other"


def test_link_scan_reads_only_http_addresses() -> None:
    html = (
        '<a href="https://external.example/a.pdf">A</a>. See http://external.example/b.'
        ' <a href="//external.example/no-scheme.pdf">B</a> <a href="page">C</a>'
        ' <a href="https://external.example/w?title=A_(film)&amp;oldid=1">D</a>'
        " (see https://external.example/c)"
    )
    assert [finding.target for finding in scan_links("p", html)] == [
        "//external.example/a.pdf",
        "//external.example/b",
        "//external.example/c",
        # The file holds `&amp;`. The address has `&`.
        "//external.example/w?title=A_(film)&oldid=1",
    ]


def test_zimcheck_report_gives_findings_and_other_lines() -> None:
    report = {
        "logs": [
            {
                "check": "url_external",
                "link": "https://external.example/photo.png",
                "path": "case-external-image",
            },
            {
                "check": "url_internal",
                "links": ["not-in-archive"],
                "normalized_link": "not-in-archive",
                "path": "case-missing-page",
            },
            {"check": "redundant", "level": "WARNING", "message": "a and b"},
        ]
    }
    findings, other = parse_zimcheck(report)
    assert findings == [
        Finding("case-external-image", "//external.example/photo.png", "needs-internet"),
        Finding("case-missing-page", "not-in-archive", "missing"),
    ]
    assert other == [{"check": "redundant", "level": "WARNING", "message": "a and b"}]


def test_score_counts_found_missed_and_false_alarms() -> None:
    reference = {("p", "a"), ("p", "b")}
    assert score(reference, {("p", "a"), ("p", "b")}).answer == "finds-all"
    partial = score(reference, {("p", "a"), ("q", "works")})
    assert (partial.found, partial.missed, partial.false_alarms) == (1, 1, 1)
    assert partial.answer == "finds-some"
    assert score(reference, {("q", "works")}).answer == "finds-none"


def test_planted_reference_holds_the_12_defects() -> None:
    reference = planted_reference(load(ROOT / "fixtures" / "planted-site" / "cases.json"))
    assert len(reference) == 12
    assert ("case-missing-image", "assets/not-in-archive.png") in reference
    assert (
        "case-external-link-no-scheme",
        "//external.example/paper-no-scheme.pdf",
    ) in reference
    assert all(case.defect for case in reference.values())
