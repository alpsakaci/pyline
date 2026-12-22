"""
Runs the Python examples of README.md, docs/*.md and the packaged agent guide.

The ```python blocks of a page are joined, in order, into one module that must
pass `mypy --strict` and run without errors (pages build on their earlier
blocks, as a reader does). A page marked `<!-- docs-test: pytest -->` is run
with pytest instead, so its test functions really run.

A block that cannot run here (it needs a database or a web framework, or it
shows code that is meant to fail) is preceded by
`<!-- docs-test: skip (reason) -->`. The reason is required.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

import pyline

mypy_api = pytest.importorskip("mypy.api")

ROOT = Path(__file__).parent.parent
SRC = ROOT / "src"
AGENT_GUIDE = SRC / "pyline" / "AGENTS.md"
PAGES = [ROOT / "README.md", AGENT_GUIDE, *sorted((ROOT / "docs").glob("*.md"))]

BLOCK = re.compile(
    r"(?:<!--\s*docs-test:\s*(?P<directive>[^>]*?)\s*-->\s*\n)?^```python\n(?P<code>.*?)^```",
    re.S | re.M,
)
SKIP = re.compile(r"^skip\s*\((?P<reason>[^)]+)\)$")
PYTEST_PAGE = "<!-- docs-test: pytest -->"


def _blocks(page: Path) -> list[str]:
    code = []
    for match in BLOCK.finditer(page.read_text()):
        directive = match.group("directive")
        if directive is None:
            code.append(match.group("code"))
            continue
        skip = SKIP.match(directive)
        assert skip and skip.group("reason").strip(), (
            f"{page.name}: unknown or reasonless docs-test directive {directive!r}; "
            "use <!-- docs-test: skip (reason) -->"
        )
    return code


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(SRC), env.get("PYTHONPATH", "")])
    env["MYPYPATH"] = str(SRC)
    return env


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_page_examples(page: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blocks = _blocks(page)
    if not blocks:
        pytest.skip("no runnable examples")
    as_pytest = PYTEST_PAGE in page.read_text()
    module = tmp_path / (f"test_{page.stem}.py" if as_pytest else f"{page.stem}_examples.py")
    module.write_text("\n\n".join(blocks))

    monkeypatch.setenv("MYPYPATH", str(SRC))
    stdout, stderr, status = mypy_api.run(
        # Later blocks may redefine an earlier example (no-redef), as docs do.
        ["--strict", "--no-incremental", "--disable-error-code", "no-redef", str(module)]
    )
    assert status == 0, f"mypy --strict failed for {page.name}:\n{stdout}{stderr}"

    if as_pytest:
        command = [sys.executable, "-m", "pytest", str(module), "-q", "-p", "no:cacheprovider",
                   "-o", "addopts=", "-o", "asyncio_mode=auto", "-W", "error::pytest.PytestUnraisableExceptionWarning"]
    else:
        # Docs must not teach deprecated APIs.
        command = [sys.executable, "-W", "error::DeprecationWarning", str(module)]
    result = subprocess.run(
        command, cwd=tmp_path, env=_env(), capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, (
        f"examples of {page.name} failed:\n{result.stdout}\n{result.stderr}"
    )


def test_skip_directive_needs_a_reason(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    page.write_text("<!-- docs-test: skip -->\n```python\nx = 1\n```\n")
    with pytest.raises(AssertionError, match="reasonless"):
        _blocks(page)


def test_skip_directive_skips_the_block(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    page.write_text(
        "```python\nx = 1\n```\n\n<!-- docs-test: skip (needs a database) -->\n```python\ny = 2\n```\n"
    )
    assert _blocks(page) == ["x = 1\n"]


def test_agent_guide_names_every_public_export() -> None:
    text = AGENT_GUIDE.read_text(encoding="utf-8")
    missing = [name for name in pyline.__all__ if f"`{name}`" not in text]
    assert not missing, f"src/pyline/AGENTS.md does not mention: {', '.join(missing)}"
