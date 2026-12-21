import asyncio
import time
from dataclasses import dataclass
from typing import Any

from pyline import Command, CommandHandler, HandlerMediator, Query, QueryHandler

mediator = HandlerMediator()


@mediator.add_middleware
async def logging_middleware(component, call_next):
    started = time.perf_counter()
    try:
        return await call_next(component)
    finally:
        elapsed = (time.perf_counter() - started) * 1000
        print(f"[log] {type(component).__name__} took {elapsed:.1f} ms")


class CacheMiddleware:
    """Caches query results; commands pass straight through."""

    def __init__(self) -> None:
        self.cache: dict[Any, Any] = {}

    async def __call__(self, component, call_next):
        if not isinstance(component, Query):
            return await call_next(component)
        if component in self.cache:
            print(f"[cache] hit for {component}")
            return self.cache[component]
        result = await call_next(component)
        self.cache[component] = result
        return result


mediator.add_middleware(CacheMiddleware())


@dataclass
class CreateUserCommand(Command):
    name: str


@mediator.register(CreateUserCommand)
class CreateUserCommandHandler(CommandHandler[CreateUserCommand]):
    async def handle(self, command: CreateUserCommand) -> None:
        print(f"Creating user: {command.name}")


@dataclass(frozen=True)
class GetUserQuery(Query[dict]):
    name: str


@mediator.register(GetUserQuery)
class GetUserQueryHandler(QueryHandler[GetUserQuery, dict]):
    async def handle(self, query: GetUserQuery) -> dict:
        await asyncio.sleep(0.1)  # simulate a slow lookup
        return {"id": 1, "name": query.name}


async def main():
    await mediator.send(CreateUserCommand(name="John Doe"))
    print(await mediator.send(GetUserQuery(name="John Doe")))
    print(await mediator.send(GetUserQuery(name="John Doe")))  # served from cache


if __name__ == "__main__":
    asyncio.run(main())
