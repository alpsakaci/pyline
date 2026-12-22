"""
Unit of work: handlers never see the session; repositories read it from the
unit of work the middleware opens around every send.

Uses an in-memory "session" so it runs without a database. With SQLAlchemy,
pass `async_sessionmaker(...).begin` instead of `InMemoryDatabase.begin`.
"""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import AsyncIterator

from pyline import (
    Command,
    CommandHandler,
    HandlerMediator,
    Query,
    QueryHandler,
    UnitOfWork,
)


@dataclass
class Session:
    pending: list[str] = field(default_factory=list)


class InMemoryDatabase:
    def __init__(self) -> None:
        self.users: list[str] = []

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[Session]:
        session = Session()
        try:
            yield session
        except BaseException:
            print(f"  rollback: {session.pending}")
            raise
        else:
            self.users.extend(session.pending)
            print(f"  commit: {session.pending}")


class UserRepository:
    def __init__(self, uow: UnitOfWork[Session], db: InMemoryDatabase) -> None:
        self.uow = uow
        self.db = db

    async def add(self, name: str) -> None:
        self.uow.current.pending.append(name)
        # Runs only if this unit commits, after the commit.
        self.uow.after_commit(lambda: print(f"  after commit: welcome email to {name}"))

    async def all(self) -> list[str]:
        return [*self.db.users, *self.uow.current.pending]


@dataclass
class RegisterUser(Command):
    name: str


@dataclass
class ListUsers(Query[list[str]]):
    pass


class RegisterUserHandler(CommandHandler[RegisterUser]):
    def __init__(self, users: UserRepository) -> None:
        self.users = users

    async def handle(self, command: RegisterUser) -> None:
        if not command.name:
            raise ValueError("name is required")
        await self.users.add(command.name)


class ListUsersHandler(QueryHandler[ListUsers, list[str]]):
    def __init__(self, users: UserRepository) -> None:
        self.users = users

    async def handle(self, query: ListUsers) -> list[str]:
        return await self.users.all()


def build_mediator(db: InMemoryDatabase) -> HandlerMediator:
    uow = UnitOfWork(db.begin)
    users = UserRepository(uow, db)  # created once
    mediator = HandlerMediator(middlewares=[uow])
    mediator.register_handler(RegisterUser, RegisterUserHandler(users))
    mediator.register_handler(ListUsers, ListUsersHandler(users))
    return mediator


async def main() -> None:
    db = InMemoryDatabase()
    mediator = build_mediator(db)

    print("RegisterUser('alp')")
    await mediator.send(RegisterUser("alp"))

    print("RegisterUser('')")
    try:
        await mediator.send(RegisterUser(""))
    except ValueError as error:
        print(f"  error: {error}")

    print(f"ListUsers -> {await mediator.send(ListUsers())}")


if __name__ == "__main__":
    asyncio.run(main())
