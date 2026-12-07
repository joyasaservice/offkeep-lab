"""Checks of the planted case list and of the pages that the build script makes. No lab."""

import importlib.util
from collections import Counter
from pathlib import Path
from types import ModuleType

import pytest

from offkeep_lab.planted import CASE_PAGE_PREFIX, ELEMENTS, load

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "fixtures" / "planted-site"


TAGS = {
    "link": "<a ",
    "image": "<img ",
    "stylesheet": "<link data-case",
    "script": "<script data-case",
    "iframe": "<iframe ",
    "media": "<video ",
    "css-image": '<link rel="stylesheet" href="assets/',
}


def _build() -> ModuleType:
    spec = importlib.util.spec_from_file_location("planted_build", SITE / "build.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_case_list_matches_the_detect_brief() -> None:
    planted = load(SITE / "cases.json")
    assert len(planted.cases) == 17
    assert Counter(case.case_class for case in planted.cases) == {
        "works": 5,
        "missing": 2,
        "needs-internet": 10,
    }
    # A defect is an item that does not open offline. The brief lists 12.
    assert [case.id for case in planted.cases if not case.defect] == [
        "internal-link",
        "internal-redirect",
        "internal-pdf",
        "internal-image",
        "internal-stylesheet",
    ]
    assert sum(case.defect for case in planted.cases) == 12
    # The reader clicks 4 of the 10 external items. The page loads the other 6 itself.
    external = [case for case in planted.cases if case.external]
    assert Counter(case.clicked for case in external) == {True: 4, False: 6}
    # Each element type has one case or more.
    assert {case.element for case in planted.cases} == set(ELEMENTS)


def test_external_targets_use_a_reserved_host() -> None:
    planted = load(SITE / "cases.json")
    # `.example` is a reserved name. It never resolves, so no web site gets a request.
    external = [case for case in planted.cases if case.external]
    assert len(external) == 10
    assert all(case.target.split("//", 1)[1].startswith("external.example/") for case in external)
    assert all(case.case_class == "needs-internet" for case in external)
    # Each external case has its own target, so a report maps to one case.
    assert len({case.target for case in external}) == 10
    assert planted.case("external-link-no-scheme").target.startswith("//")
    assert not planted.case("internal-pdf").external


def test_duplicate_case_ids_are_refused(tmp_path: Path) -> None:
    case = '{"id": "a", "element": "link", "target": "t", "text": "x", "class": "works"}'
    path = tmp_path / "cases.json"
    path.write_text(f'{{"cases": [{case}, {case}]}}', "utf-8")
    with pytest.raises(ValueError, match="not unique"):
        load(path)


def test_each_case_has_one_page_with_one_marked_element() -> None:
    build = _build()
    planted = load(SITE / "cases.json")
    entries = build.html_entries(planted)
    for case in planted.cases:
        assert case.page == f"{CASE_PAGE_PREFIX}{case.id}"
        _, content = entries[case.page]
        if case.element == "script-link":
            # The page file holds no link. The script makes it in the browser.
            assert "<a " not in content and "data-case=" not in content
            assert 'createElement("a")' in content and f'"{case.target}"' in content
            continue
        assert content.count(f'data-case="{case.id}"') == 1
        assert content.count("data-case=") == 1
        assert TAGS[case.element] in content
    # Internal targets that must exist are entries; the missing one is not.
    assert build.TARGET_PAGE in entries
    assert "not-in-archive" not in entries
    assert f'href="{planted.cases[0].page}"' in entries[build.MAIN_PAGE][1]


def test_generated_files_have_valid_headers() -> None:
    build = _build()
    assert build.png(2, 2, (1, 2, 3)).startswith(b"\x89PNG\r\n\x1a\n")
    document = build.pdf("Text")
    assert document.startswith(b"%PDF-1.4") and document.rstrip().endswith(b"%%EOF")


def test_built_archive_holds_the_planted_entries(tmp_path: Path) -> None:
    from libzim.reader import Archive

    build = _build()
    planted = load(SITE / "cases.json")
    path = tmp_path / "planted.zim"
    build.write_zim(planted, path)
    archive = Archive(path)
    assert archive.check()
    assert archive.main_entry.get_item().path == build.MAIN_PAGE
    for case in planted.cases:
        assert archive.has_entry_by_path(case.page)
    assert archive.get_entry_by_path(build.REDIRECT_PATH).is_redirect
    assert archive.get_entry_by_path(build.INCLUDED_PDF).get_item().mimetype == build.PDF_MIME
    # Each internal target of a case that works is an entry. No other target is an entry.
    for case in planted.cases:
        assert archive.has_entry_by_path(case.target) == (case.case_class == "works")
    # The style sheet of the `css-image` case is in the archive. Its image is not.
    sheet = archive.get_entry_by_path(build.css_image_path(planted.case("external-css-image")))
    assert b"https://external.example/background.png" in bytes(sheet.get_item().content)
