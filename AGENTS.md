# Working on PyLine

Instructions for AI agents (and people) changing this library. To write an application that uses PyLine, read [`src/pyline/AGENTS.md`](src/pyline/AGENTS.md) instead. Setup and the release steps are in [CONTRIBUTING.md](CONTRIBUTING.md); the reasons behind the design are in [docs/architecture.md](docs/architecture.md).

PyLine is a small, typed, async mediator for Python 3.10+, published on PyPI as `pyline-core` and imported as `pyline`.

## Commands

The tools live in `./venv` (`python -m venv venv && ./venv/bin/pip install -e ".[dev]"`).

| Command | What it checks |
|---|---|
| `make test` | All tests, with coverage |
| `make lint` | `mypy --strict` on `src` and `examples` |
| `make docs-test` | The Python examples in README, `docs/` and the agent guide |
| `make docs` | The docs site, with broken links as errors |
| `PYTHONPATH=src ./venv/bin/python examples/<file>.py` | One example; CI runs them all |

`tests/test_recipe.py` is skipped unless `fastapi`, `sqlalchemy[asyncio]`, `aiosqlite` and `httpx` are installed. CI runs it, so install them before changing the recipe or the outbox.

## Where things are

| Path | Content |
|---|---|
| `src/pyline/handler_mediator.py`, `command.py`, `query.py` | Messages, handlers, registration, `send` |
| `src/pyline/middleware.py` | Middleware protocols for messages and events |
| `src/pyline/unit_of_work.py` | Transaction per `send`, `before_commit`, `after_commit` |
| `src/pyline/event_bus.py`, `base_event.py`, `event_handler.py`, `outbox.py` | Events, background dispatch, outbox relay |
| `src/pyline/pipe.py` | `Pipe` |
| `src/pyline/_generics.py` | Internal: reads the types a handler declares |
| `src/pyline/__init__.py` | Public exports (`__all__`) and `__version__` |
| `src/pyline/AGENTS.md` | Guide for agents in projects that use PyLine; shipped in the package |
| `tests/typecheck/` | Typing behaviour, including code that must fail mypy |

## Design rules

Do not change these as a side effect of other work. If a task seems to need it, ask first.

- **No runtime dependencies.** Integrations are protocols the application implements; code for a specific library belongs in `docs/recipes.md`.
- **No global instances** and no hidden default mediator or bus.
- **Messages resolve by exact class, events by `isinstance`.** No fallback to a base class's handler.
- **Handlers are created once and never see a session.** Repositories read `UnitOfWork.current`, which belongs to the task that called `send`.
- **Middleware chains belong to an instance**, not to message types; the first middleware is the outermost.
- **Errors from handlers pass through `send` unchanged.** `PyLineError` subclasses are for misuse of the library.
- **PyLine starts no long-running task of its own.** The application runs `OutboxRelay.run()`.
- **Wrong wiring fails early:** in mypy where the type system can express it, otherwise at registration.

## Making a change

1. Write a test that fails without the change. Coverage stays at 100%.
2. If typing behaviour changes, add a case to `tests/typecheck/`. mypy versions report some errors on different lines, so keep a statement that must fail on one line.
3. Give public classes, functions and aliases a Google-style docstring (the API reference is generated from it), and export new names in `__init__.py`'s `__all__`.
4. Update what the change affects: the page in `docs/`, `docs/api.md` for a new name, `README.md`, and `src/pyline/AGENTS.md`.
5. Add an entry to `CHANGELOG.md`, under `## [Unreleased]` if the next version is not decided.
6. Run `make test`, `make lint` and `make docs`.

Docs examples run as tests: the `python` blocks of a page are joined in order into one module. A block that cannot run needs `<!-- docs-test: skip (reason) -->` on the line before it.

## Versions, commits and releases

- Semantic versioning: a change that can break a working application needs a major version and an entry in the upgrade guide.
- Commit messages are in English, with a prefix: `feat:`, `fix:`, `docs:`, `test:`, or `feat!:` for a breaking change.
- Do not commit, push, tag or publish unless asked. A `v*` tag publishes to PyPI, which cannot be undone: push `main` first, wait for CI to pass, then tag.
