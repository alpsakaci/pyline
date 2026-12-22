import importlib.util
from pathlib import Path

import pytest

import pyline

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("release_notes", ROOT / "scripts" / "release_notes.py")
assert spec is not None and spec.loader is not None
release_notes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_notes)


def test_current_version_has_changelog_section() -> None:
    notes = release_notes.section(pyline.__version__, (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
    assert "\n### " in "\n" + notes


def test_section_stops_at_next_version_and_rejects_missing() -> None:
    text = "# Changelog\n\n## [2.0.0] - 2026-01-02\n### Added\n- b\n\n## [1.0.0] - 2026-01-01\n- a\n"
    assert release_notes.section("2.0.0", text) == "### Added\n- b\n"
    assert release_notes.section("1.0.0", text) == "- a\n"
    with pytest.raises(ValueError, match="no section for 3.0.0"):
        release_notes.section("3.0.0", text)
