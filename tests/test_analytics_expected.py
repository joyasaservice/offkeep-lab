"""The expected-value rules of `analytics` (experiments/analytics/expected.py), on small inputs."""

import datetime
import importlib.util
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "analytics_expected", ROOT / "experiments/analytics/expected.py"
)
assert _spec and _spec.loader
expected = importlib.util.module_from_spec(_spec)
sys.modules["analytics_expected"] = expected
_spec.loader.exec_module(expected)

T0 = 1_795_000_000 - 1_795_000_000 % 3600  # a clock hour


def req(kind: str, path: str, ts: float, status: int = 200, device: str = "d00") -> dict[str, Any]:
    time = datetime.datetime.fromtimestamp(ts, datetime.UTC).isoformat()
    return {"kind": kind, "path": path, "ts": ts, "time": time, "status": status, "device": device}


def test_offspot_slots_align_on_first_request() -> None:
    # Activity at minutes 9-11 and 26-30 of a period starting at 9: slots 9, 19, 29.
    assert expected.offspot_slots([T0 + 9 * 60, T0 + 11 * 60, T0 + 26 * 60, T0 + 30 * 60]) == 30
    assert expected.offspot_slots([T0 + 60, T0 + 61]) == 10
    # Never more than six slots; late requests land in the last one.
    assert expected.offspot_slots([T0 + m * 60 for m in range(0, 62, 5)]) == 60


def test_offspot_activity_counts_every_content_request_per_hour() -> None:
    rs = [
        req("article", "/content/corpus_en/A", T0 + 60),
        req("asset", "/content/corpus_en/_mw_/x.css", T0 + 61),
        req("notfound", "/content/corpus_fr/Missing_1", T0 + 25 * 60, 404),
        req("search", "/search?pattern=a&books.name=corpus_en", T0 + 40 * 60),
        req("article", "/content/corpus_en/B", T0 + 3600 + 5),
    ]
    activity = expected.offspot_activity(rs, ["corpus_en", "corpus_fr"])
    day = str(rs[0]["time"])[:10]
    assert activity["corpus_en"][day] == 20  # one slot in each of two hours
    assert activity["corpus_fr"][day] == 10
    assert activity["all"][day] == 30  # hour 1: slots at 1 and 21 minutes; hour 2: one slot


def test_pages_and_visits() -> None:
    rs = [
        req("home", "/content/corpus_en/", T0, 302),
        req("home-target", "/content/corpus_en/index", T0 + 1),
        req("asset", "/content/corpus_en/_mw_/x.css", T0 + 2),
        req("article", "/content/corpus_en/%C3%89lectrode", T0 + 100),
        req("suggest", "/suggest?content=corpus_en&term=ac", T0 + 200),
        req("article", "/content/corpus_en/A", T0 + 200 + 31 * 60),
    ]
    day = str(rs[0]["time"])[:10]
    assert expected.home_visits(rs)[(day, "corpus_en")] == 1
    assert expected.content_pages_by_zim(rs)[(day, "corpus_en")] == 3
    assert expected.content_pages_by_path(rs)[(day, "/content/corpus_en/Électrode")] == 1
    assert len(expected.matomo_default_tracked(rs)) == 4  # suggest counts; asset and 302 do not
    assert expected.visits(expected.matomo_default_tracked(rs))[day] == 2
