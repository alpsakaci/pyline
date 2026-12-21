# Contributing to PyLine

Thank you for your interest in contributing to PyLine!

## Development Setup

1. Clone the repository.
2. Create a virtual environment: `python -m venv venv`.
3. Install the package with development tools: `pip install -e ".[dev]"`.

## Standards

- **Formatting**: We use `black` for code formatting.
- **Typing**: All core logic must pass `mypy --strict src`. Typing behaviour that must fail (wrong handler pairings and similar) is covered by files in `tests/typecheck/`. The examples must pass too: `MYPYPATH=src mypy --strict examples` (`make lint` runs both).
- **Testing**: Maintain 100% code coverage. Run tests with `pytest`.

## Pull Request Process

1. Ensure all tests pass.
2. Update `CHANGELOG.md` if applicable.
3. Submit your PR for review.

## Releasing

The version lives in one place: `__version__` in `src/pyline/__init__.py` (`pyproject.toml` reads it).

1. Set `__version__`, add the release to `CHANGELOG.md`, and commit.
2. Tag and push: `git tag v<version> && git push origin main v<version>`.
3. The `Publish to PyPI` workflow runs the CI matrix, builds the sdist and wheel, checks that the tag matches `__version__`, and uploads to PyPI with trusted publishing (no token).
