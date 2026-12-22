from dataclasses import dataclass

from pyline import Command, CommandHandler, HandlerMediator, Query, QueryHandler

mediator = HandlerMediator()


@dataclass
class CreateUser(Command):
    name: str


@dataclass
class CountUsers(Query[int]):
    pass


@mediator.handler
class CreateUserHandler(CommandHandler[CreateUser]):
    async def handle(self, command: CreateUser) -> None: ...

    def extra(self) -> str:
        return "the class keeps its own type"


class CountUsersHandler(QueryHandler[CountUsers, int]):
    async def handle(self, query: CountUsers) -> int:
        return 0


extra: str = CreateUserHandler().extra()
mediator.add_handler(CountUsersHandler())


@mediator.register(CreateUser)
class Registered(CommandHandler[CreateUser]):
    async def handle(self, command: CreateUser) -> None: ...

    def extra(self) -> str:
        return "@register no longer turns the class into Any"


still_typed: str = Registered().extra()
not_a_str: int = Registered().extra()  # E: assignment

mediator.add_handler(object())  # E: arg-type


class NotAHandler:
    pass


mediator.handler(NotAHandler)  # E: type-var
