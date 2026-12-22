"""
Prints the CHANGELOG.md section of a version, for the GitHub release notes.

Usage: python scripts/release_notes.py 5.0.0
"""
import re
import sys
from pathlib import Path

CHANGELOG = Path(__file__).resolve().parent.parent / "CHANGELOG.md"


def section(version: str, text: str) -> str:
    """The body of `## [version]` up to the next `## [` heading; ValueError if missing."""
    match = re.search(
        rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.MULTILINE | re.DOTALL
    )
    if match is None or not match.group(1).strip():
        raise ValueError(f"CHANGELOG.md has no section for {version}")
    return match.group(1).strip() + "\n"


if __name__ == "__main__":
    print(section(sys.argv[1].removeprefix("v"), CHANGELOG.read_text(encoding="utf-8")), end="")
