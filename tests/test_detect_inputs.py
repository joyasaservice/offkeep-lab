"""Checks that the files of the `detect` experiment name the same archives. No lab."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVES = ROOT / "experiments" / "detect" / "archives.toml"
KIWIX = ROOT / "lab" / "apps" / "kiwix" / "compose.yaml"
SHA256 = re.compile(r"[0-9a-f]{64}")


def _archives() -> dict[str, dict[str, object]]:
    return tomllib.loads(ARCHIVES.read_text(encoding="utf-8"))


def test_kiwix_recipe_serves_each_archive_of_its_folder() -> None:
    # `detect` and `analytics` use the same recipe. Each runner fills the folder itself.
    assert 'command: ["*.zim"]' in KIWIX.read_text(encoding="utf-8")


def test_only_the_official_archive_has_a_fixed_checksum() -> None:
    archives = _archives()
    assert set(archives) == {"planted", "cyborg"}
    assert SHA256.fullmatch(str(archives["cyborg"]["sha256"]))
    # Each build of planted.zim gives different bytes, so the file pins no checksum for it.
    assert "sha256" not in archives["planted"]
