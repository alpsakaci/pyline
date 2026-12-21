"""Runs mypy --strict on tests/typecheck/ and compares errors with `# E:` markers."""
import os
import re
from pathlib import Path

import pytest

mypy_api = pytest.importorskip("mypy.api")

TYPECHECK_DIR = Path(__file__).parent / "typecheck"
SRC_DIR = Path(__file__).parent.parent / "src"
MARKER = re.compile(r"#\s*E:\s*([\w-]+)\s*$")
ERROR = re.compile(r"^(?P<file>[^:]+):(?P<line>\d+): error: .*\[(?P<code>[\w-]+)\]$")


def _expected(path: Path) -> set[tuple[int, str]]:
    found = set()
    for number, line in enumerate(path.read_text().splitlines(), start=1):
        match = MARKER.search(line)
        if match:
            found.add((number, match.group(1)))
    return found


@pytest.mark.parametrize("path", sorted(TYPECHECK_DIR.glob("*.py")), ids=lambda p: p.name)
def test_typecheck_expectations(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MYPYPATH", str(SRC_DIR))
    stdout, stderr, _ = mypy_api.run(
        ["--strict", "--no-incremental", "--no-error-summary", "--show-error-codes", str(path)]
    )
    assert not stderr, stderr

    actual = set()
    for line in stdout.splitlines():
        match = ERROR.match(line)
        if match:
            actual.add((int(match.group("line")), match.group("code")))

    assert actual == _expected(path), stdout
