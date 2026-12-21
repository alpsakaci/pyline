"""
Checked by tests/test_typecheck.py with `mypy --strict`, never imported.

A line ending in `# E: <code>` must produce exactly that mypy error;
every other line must type-check cleanly. A wrong pairing is reported as
"Cannot infer value of type parameter ..." [misc] by mypy.
"""
from dataclasses import dataclass
from typing import Any

from pyline import Command, CommandHandler, HandlerMediator, Query, QueryHandler


@dataclass
class CreateUser(Command):
    name: str


@dataclass
class CreateAdmin(CreateUser):
    pass


@dataclass
class DeleteUser(Command):
    user_id: int


@dataclass
class GetUser(Query[dict[str, Any]]):
    user_id: int


@dataclass
class GetOrder(Query[int]):
    order_id: int


class CreateUserHandler(CommandHandler[CreateUser]):
    async def handle(self, command: CreateUser) -> None: ...


class GetUserHandler(QueryHandler[GetUser, dict[str, Any]]):
    async def handle(self, query: GetUser) -> dict[str, Any]:
        return {"id": query.user_id}


class AnyCommandHandler(CommandHandler[Command]):
    async def handle(self, command: Command) -> None: ...


def register(mediator: HandlerMediator) -> None:
    # Matching pairs.
    mediator.register_handler(CreateUser, CreateUserHandler())
    mediator.register_handler(GetUser, GetUserHandler())
    # A handler for a base type may serve a subclass.
    mediator.register_handler(CreateAdmin, CreateUserHandler())
    mediator.register_handler(DeleteUser, AnyCommandHandler())

    # Wrong message type for the handler.
    mediator.register_handler(DeleteUser, CreateUserHandler())  # E: misc
    mediator.register_handler(GetOrder, GetUserHandler())  # E: misc
    # A handler for a subclass cannot serve its base type.
    mediator.register_handler(Command, CreateUserHandler())  # E: misc
    # Command paired with a query handler and the other way round.
    mediator.register_handler(CreateUser, GetUserHandler())  # E: misc
    mediator.register_handler(GetUser, CreateUserHandler())  # E: misc


async def send_in_object_context(mediator: HandlerMediator) -> None:
    # The result may be used where any type is accepted.
    print(f"{await mediator.send(GetUser(1))}")
    anything: object = await mediator.send(GetOrder(1))
    total: int = await mediator.send(GetOrder(1))
    wrong: str = await mediator.send(GetOrder(1))  # E: arg-type
