# Contributing to PyLine

Thank you for your interest in contributing to PyLine!

AI agents: start with [AGENTS.md](AGENTS.md).

## Development Setup

1. Clone the repository.
2. Create a virtual environment: `python -m venv venv`.
3. Install the package with development tools: `pip install -e ".[dev]"`.

## Standards

- **Formatting**: We use `black` for code formatting.
- **Typing**: All core logic must pass `mypy --strict src`. Typing behaviour that must fail (wrong handler pairings and similar) is covered by files in `tests/typecheck/`. The examples must pass too: `MYPYPATH=src mypy --strict examples` (`make lint` runs both).
- **Testing**: Maintain 100% code coverage. Run tests with `pytest`.

## Documentation

The docs site is built with MkDocs from `docs/` and deployed to GitHub Pages on every push to `main`.

- `make docs` builds it with `--strict` (broken links and API references fail); `make serve-docs` serves it at http://127.0.0.1:8000 with live reload.
- **Examples are tested.** `tests/test_docs.py` joins the ```` ```python ```` blocks of `README.md` and each page in `docs/`, in order, into one module that must pass `mypy --strict` and run. A page marked `<!-- docs-test: pytest -->` runs with pytest instead. Write examples that build on the earlier blocks of the same page and run without network or database.
- A block that cannot run (it needs a database or a web framework, or shows code that fails on purpose) is preceded by `<!-- docs-test: skip (reason) -->`; the reason is required. Check such blocks by hand and say how in the page. The recipe page is the exception: `tests/test_recipe.py` type-checks and runs its blocks (skipped locally unless `fastapi`, `sqlalchemy[asyncio]`, `aiosqlite` and `httpx` are installed; the CI `recipe` job installs them).
- The API reference is generated from docstrings (Google style: `Args:`, `Returns:`, `Raises:`). Public classes, functions and type aliases need one.
- `src/pyline/AGENTS.md`, the guide for AI agents in projects that use PyLine, ships in the package and is included in the docs site. Its example is tested too, and it must name every public export.
- Write plainly: say what something does and when to use it; link to the [Errors and Logging](https://alpsakaci.github.io/pyline/errors/) page rather than repeating it.

## Pull Request Process

1. Ensure all tests pass.
2. Update `CHANGELOG.md` if applicable.
3. Submit your PR for review.

## Releasing

The version lives in one place: `__version__` in `src/pyline/__init__.py` (`pyproject.toml` reads it).

1. Set `__version__`, add the release to `CHANGELOG.md`, and commit.
2. Tag and push: `git tag v<version> && git push origin main v<version>`.
3. The `Publish to PyPI` workflow runs the CI matrix, builds the sdist and wheel, checks that the tag matches `__version__`, and uploads to PyPI with trusted publishing (no token).
