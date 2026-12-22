"""
Checked by tests/test_typecheck.py with `mypy --strict`, never imported.

A line ending in `# E: <code>` must produce exactly that mypy error.
"""
from typing import Any

from pyline import CallNext, HandlerMediator, Message, Middleware


async def named_like_the_protocol(component: Message, call_next: CallNext) -> Any:
    return await call_next(component)


async def named_freely(message: Message, next_: CallNext) -> Any:
    return await next_(message)


class ClassMiddleware:
    async def __call__(self, msg: Message, nxt: CallNext) -> Any:
        return await nxt(msg)


async def missing_call_next(message: Message) -> Any:
    return None


ok: list[Middleware] = [named_like_the_protocol, named_freely, ClassMiddleware()]
mediator = HandlerMediator(middlewares=ok)
mediator.add_middleware(named_freely)
mediator.add_middleware(missing_call_next)  # E: arg-type


# Event middlewares: the same shape, for events.
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from pyline import BaseEvent, EventBus, EventCallNext, EventMiddleware, UnitOfWork


async def log_events(event: BaseEvent, next_: EventCallNext) -> None:
    await next_(event)


@asynccontextmanager
async def begin() -> AsyncIterator[object]:
    yield object()


uow = UnitOfWork(begin)
as_message_middleware: Middleware = uow  # one unit of work for both buses
as_event_middleware: EventMiddleware = uow
bus = EventBus(middlewares=[log_events, uow], unit_of_work=uow)
bus.add_middleware(log_events)
bus.add_middleware(named_freely)  # E: arg-type
