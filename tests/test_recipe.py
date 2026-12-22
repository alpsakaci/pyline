"""
Runs the FastAPI + SQLAlchemy recipe (docs/recipes.md) end to end on SQLite.

The recipe's code blocks are joined into one module, checked with
`mypy --strict` and exercised through FastAPI's test client. Skipped unless
fastapi, sqlalchemy, aiosqlite and httpx are installed; CI runs it in the
`recipe` job.
"""
import asyncio
import importlib.util
import os
import re
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")
pytest.importorskip("aiosqlite")
pytest.importorskip("httpx")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from pyline import OutboxFailureCounter  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def recipe_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = (ROOT / "docs" / "recipes.md").read_text(encoding="utf-8")
    blocks = re.findall(r"^```python\n(.*?)^```", text, re.DOTALL | re.MULTILINE)
    path = tmp_path_factory.mktemp("recipe") / "recipe_app.py"
    path.write_text("\n\n".join(blocks), encoding="utf-8")
    return path


@pytest.fixture
def r(recipe_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    """A fresh import of the recipe, on its own SQLite database."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'app.db'}")
    name = f"recipe_app_{uuid.uuid4().hex}"
    spec = importlib.util.spec_from_file_location(name, recipe_file)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    yield module
    del sys.modules[name]


class App:
    """The recipe's endpoints behind a test client, with helpers."""

    def __init__(self, r: ModuleType, lifespan: Any) -> None:
        self.r = r
        app = FastAPI(lifespan=lifespan)
        app.post("/users", status_code=201)(r.register_user)
        app.get("/users/{user_id}")(r.get_user)
        self.client = TestClient(app)

    def __enter__(self) -> "App":
        self.client.__enter__()
        self.container = self.client.app.state.container  # type: ignore[attr-defined]
        self.uow = self.container.commands.middlewares[1]
        self.run(self._create_tables)
        return self

    def __exit__(self, *exc: Any) -> None:
        self.client.__exit__(*exc)

    def run(self, function: Any, *args: Any) -> Any:
        return self.client.portal.call(function, *args)  # type: ignore[union-attr]

    async def _create_tables(self) -> None:
        async with self.container.engine.begin() as conn:
            await conn.run_sync(self.r.Base.metadata.create_all)

    def store(self, **kwargs: Any) -> Any:
        return self.r.SqlOutboxStore(self.uow, self.r.async_sessionmaker(self.container.engine), **kwargs)

    def outbox(self) -> list[Any]:
        async def rows() -> list[Any]:
            o = self.r.OutboxRow
            async with self.container.engine.connect() as conn:
                result = await conn.execute(
                    select(o.event_type, o.dispatched_at, o.failed_at, o.attempts).order_by(o.position)
                )
                return list(result.all())
        return self.run(rows)  # type: ignore[no-any-return]


def plain(r: ModuleType) -> App:
    return App(r, r.lifespan)


def with_relay(r: ModuleType) -> App:
    return App(r, r.lifespan_with_outbox)


def without_relay(r: ModuleType) -> App:
    """The outbox container, but no background relay: the test delivers."""
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = r.build_container_with_outbox(os.environ["DATABASE_URL"])
        app.state.container = container
        yield
        await container.events.shutdown(timeout=10)
        await container.engine.dispose()
    return App(r, lifespan)


def test_recipe_type_checks(recipe_file: Path, tmp_path: Path) -> None:
    pytest.importorskip("mypy")
    result = subprocess.run(
        [sys.executable, "-m", "mypy", "--strict", "--cache-dir", str(tmp_path / "cache"), str(recipe_file)],
        capture_output=True, text=True, cwd=tmp_path, env={**os.environ, "MYPYPATH": str(ROOT / "src")},
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_register_read_and_missing(r: ModuleType) -> None:
    with plain(r) as app:
        created = app.client.post("/users", json={"name": "alp"})
        assert created.status_code == 201
        user_id = created.json()["id"]
        assert app.client.get(f"/users/{user_id}").json() == {"id": user_id, "name": "alp"}
        assert app.client.get(f"/users/{uuid.uuid4()}").status_code == 404


def test_events_after_commit_read_committed_data(r: ModuleType) -> None:
    seen: list[str | None] = []

    with plain(r) as app:
        users = r.UserRepository(app.uow)

        class ReadsUser(r.EventHandler[r.UserRegistered]):  # type: ignore[name-defined,misc]
            async def handle(self, event: Any) -> None:
                user = await users.get(event.user_id)  # in its own transaction
                seen.append(user.name if user else None)

        app.container.events.subscribe(r.UserRegistered, ReadsUser())
        app.client.post("/users", json={"name": "alp"})
        with pytest.raises(Exception, match="UNIQUE"):
            app.client.post("/users", json={"name": "alp"})  # rolled back: no event
        app.run(app.container.events.wait_for_completion)

    assert seen == ["alp"]


def test_background_relay_delivers_stored_events(r: ModuleType) -> None:
    seen: list[tuple[str, str, str | None]] = []

    with with_relay(r) as app:
        users = r.UserRepository(app.uow)

        class ReadsUser(r.EventHandler[r.UserRegistered]):  # type: ignore[name-defined,misc]
            async def handle(self, event: Any) -> None:
                user = await users.get(event.user_id)
                seen.append((type(event.event_id).__name__, type(event.occurred_on).__name__, user.name if user else None))

        app.container.events.subscribe(r.UserRegistered, ReadsUser())
        app.client.post("/users", json={"name": "alp"})
        with pytest.raises(Exception, match="UNIQUE"):
            app.client.post("/users", json={"name": "alp"})

        for _ in range(200):  # until the relay has marked it dispatched
            rows = app.outbox()
            if rows and rows[0].dispatched_at is not None:
                break
            app.run(asyncio.sleep, 0.01)

    assert seen == [("UUID", "datetime", "alp")]  # woken by the commit, types restored
    assert len(rows) == 1 and rows[0].dispatched_at is not None  # the rollback stored nothing


def test_failed_event_is_retried_and_counted_in_the_database(r: ModuleType) -> None:
    calls: list[str] = []

    class FailsOnce(r.EventHandler[r.UserRegistered]):  # type: ignore[name-defined,misc]
        async def handle(self, event: Any) -> None:
            calls.append("call")
            if len(calls) == 1:
                raise RuntimeError("first delivery fails")

    with without_relay(r) as app:
        app.container.events.subscribe(r.UserRegistered, FailsOnce())
        relay = r.OutboxRelay(app.store(lease=timedelta(0)), app.container.events, backoff=0)
        assert isinstance(relay.store, OutboxFailureCounter)
        app.client.post("/users", json={"name": "alp"})

        assert app.run(relay.dispatch_pending) == 0
        [row] = app.outbox()
        assert row.attempts == 1 and row.dispatched_at is None
        assert app.run(relay.dispatch_pending) == 1
        [row] = app.outbox()
        assert row.dispatched_at is not None

    assert calls == ["call", "call"]


def test_event_that_keeps_failing_is_set_aside_across_restarts(r: ModuleType) -> None:
    class AlwaysFails(r.EventHandler[r.UserRegistered]):  # type: ignore[name-defined,misc]
        async def handle(self, event: Any) -> None:
            raise RuntimeError("always")

    with without_relay(r) as app:
        app.container.events.subscribe(r.UserRegistered, AlwaysFails())
        app.client.post("/users", json={"name": "poison"})
        for _ in range(3):  # a new relay each time: the count lives in the table
            relay = r.OutboxRelay(app.store(lease=timedelta(0)), app.container.events, max_attempts=3, backoff=0)
            app.run(relay.dispatch_pending)

        [row] = app.outbox()

    assert row.attempts == 3 and row.failed_at is not None and row.dispatched_at is None


def test_two_relays_deliver_each_event_once(r: ModuleType) -> None:
    delivered: list[uuid.UUID] = []

    class Slow(r.EventHandler[r.UserRegistered]):  # type: ignore[name-defined,misc]
        async def handle(self, event: Any) -> None:
            await asyncio.sleep(0.02)
            delivered.append(event.event_id)

    with without_relay(r) as app:
        for name in "abcdef":
            app.client.post("/users", json={"name": name})
        app.container.events.subscribe(r.UserRegistered, Slow())
        relays = [r.OutboxRelay(app.store(), app.container.events, batch_size=1) for _ in range(2)]

        async def both() -> list[int]:
            return list(await asyncio.gather(*(relay.dispatch_pending() for relay in relays)))

        counts = app.run(both)
        rows = app.outbox()

    assert sum(counts) == 6 and all(counts)  # both worked, nothing twice
    assert len(delivered) == len(set(delivered)) == 6
    assert all(row.dispatched_at is not None for row in rows)


def test_lease_of_a_dead_relay_runs_out(r: ModuleType) -> None:
    delivered: list[str] = []

    class Records(r.EventHandler[r.UserRegistered]):  # type: ignore[name-defined,misc]
        async def handle(self, event: Any) -> None:
            delivered.append("ok")

    with without_relay(r) as app:
        app.container.events.subscribe(r.UserRegistered, Records())
        app.client.post("/users", json={"name": "alp"})
        dead = app.store(lease=timedelta(milliseconds=200))
        survivor = r.OutboxRelay(app.store(), app.container.events)

        async def scenario() -> tuple[int, int]:
            assert len(await dead.pending(10)) == 1  # claimed, then the process "dies"
            before = await survivor.dispatch_pending()
            await asyncio.sleep(0.25)
            return before, await survivor.dispatch_pending()

        assert app.run(scenario) == (0, 1)

    assert delivered == ["ok"]
