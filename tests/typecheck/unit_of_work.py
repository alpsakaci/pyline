"""Checked by tests/test_typecheck.py with `mypy --strict`, never imported."""
from contextlib import asynccontextmanager
from typing import AsyncIterator

from pyline import HandlerMediator, Middleware, UnitOfWork


class Session:
    def add(self, row: object) -> None: ...


@asynccontextmanager
async def begin() -> AsyncIterator[Session]:
    yield Session()


uow = UnitOfWork(begin)  # inferred as UnitOfWork[Session]
as_middleware: Middleware = uow
mediator = HandlerMediator(middlewares=[uow])


def repository_code() -> None:
    uow.current.add(object())
    name: str = uow.current  # E: assignment


async def invalidate() -> None: ...


def log_commit() -> None: ...


def needs_key(key: str) -> None: ...


def handler_code() -> None:
    uow.after_commit(invalidate)  # async callback
    uow.after_commit(log_commit)  # plain callback
    uow.after_commit(lambda: None)
    uow.after_commit(needs_key)  # E: arg-type
