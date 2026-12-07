"""The planted cases of `planted.zim`: one list for the build script and for the scoring code."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

CaseClass = Literal["works", "missing", "needs-internet"]
Element = Literal[
    "link", "script-link", "image", "stylesheet", "script", "iframe", "media", "css-image"
]
CLASSES: tuple[CaseClass, ...] = ("works", "missing", "needs-internet")
ELEMENTS: tuple[Element, ...] = (
    "link",
    "script-link",
    "image",
    "stylesheet",
    "script",
    "iframe",
    "media",
    "css-image",
)
# The reader must click these elements. The page loads each other element itself.
CLICKED: frozenset[Element] = frozenset({"link", "script-link"})
CASE_PAGE_PREFIX = "case-"


@dataclass(frozen=True)
class Case:
    """One planted item. `page` is the archive entry that holds it."""

    id: str
    element: Element
    target: str
    text: str
    case_class: CaseClass

    @property
    def page(self) -> str:
        return f"{CASE_PAGE_PREFIX}{self.id}"

    @property
    def external(self) -> bool:
        return self.target.startswith(("http://", "https://", "//"))

    @property
    def clicked(self) -> bool:
        return self.element in CLICKED

    @property
    def opens_offline(self) -> bool:
        return self.case_class == "works"

    @property
    def defect(self) -> bool:
        """A defect is an item that does not open offline."""
        return not self.opens_offline


@dataclass(frozen=True)
class Planted:
    cases: tuple[Case, ...]

    def case(self, case_id: str) -> Case:
        return next(case for case in self.cases if case.id == case_id)


def _case(raw: dict[str, Any]) -> Case:
    element, case_class = raw["element"], raw["class"]
    if element not in ELEMENTS:
        raise ValueError(f"unknown element: {element}")
    if case_class not in CLASSES:
        raise ValueError(f"unknown class: {case_class}")
    return Case(
        id=str(raw["id"]),
        element=element,
        target=str(raw["target"]),
        text=str(raw["text"]),
        case_class=case_class,
    )


def load(path: Path) -> Planted:
    """Read `cases.json`. Each case ID must be unique."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    cases = tuple(_case(item) for item in raw["cases"])
    ids = [case.id for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("case IDs are not unique")
    return Planted(cases=cases)
