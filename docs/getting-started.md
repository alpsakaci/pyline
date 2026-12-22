# Getting Started

## Installation

PyLine Core needs Python 3.10 or newer and has no runtime dependencies.

```bash
pip install pyline-core
```

The package is imported as `pyline`. It ships type information (`py.typed`), so `mypy` and IDEs check your handlers and `send` calls out of the box.

## Your First Application

The program below is complete: save it as `app.py` and run `python app.py`. It places an order with a command, reads it back with a query, times every call with a middleware, and sends a confirmation from an event handler in the background.

```python
import asyncio
import time
from dataclasses import dataclass
from typing import Any

from pyline import (
    BaseEvent,
    CallNext,
    Command,
    CommandHandler,
    EventBus,
    EventHandler,
    HandlerMediator,
    Message,
    Query,
    QueryHandler,
)


# 1. Messages: a command changes state, a query returns a declared type.
@dataclass
class PlaceOrder(Command):
    order_id: int
    item: str
    quantity: int


@dataclass
class GetOrder(Query[dict[str, Any]]):
    order_id: int


# 2. An event: something that happened, for side effects in the background.
@dataclass(frozen=True, kw_only=True)
class OrderPlaced(BaseEvent):
    order_id: int


# 3. Handlers get their dependencies once, in the constructor.
class OrderStore:
    def __init__(self) -> None:
        self.orders: dict[int, dict[str, Any]] = {}


class PlaceOrderHandler(CommandHandler[PlaceOrder]):
    def __init__(self, store: OrderStore, bus: EventBus) -> None:
        self.store = store
        self.bus = bus

    async def handle(self, command: PlaceOrder) -> None:
        if command.quantity < 1:
            raise ValueError("quantity must be at least 1")
        self.store.orders[command.order_id] = {"item": command.item, "quantity": command.quantity}
        self.bus.publish(OrderPlaced(order_id=command.order_id))


class GetOrderHandler(QueryHandler[GetOrder, dict[str, Any]]):
    def __init__(self, store: OrderStore) -> None:
        self.store = store

    async def handle(self, query: GetOrder) -> dict[str, Any]:
        return self.store.orders[query.order_id]


class SendConfirmation(EventHandler[OrderPlaced]):
    async def handle(self, event: OrderPlaced) -> None:
        print(f"confirmation sent for order {event.order_id}")


# 4. A middleware wraps every send: commands and queries alike.
async def timing(message: Message, call_next: CallNext) -> Any:
    started = time.perf_counter()
    try:
        return await call_next(message)
    finally:
        print(f"{type(message).__name__}: {(time.perf_counter() - started) * 1000:.2f} ms")


# 5. The composition root: build everything once, in one place.
def build() -> tuple[HandlerMediator, EventBus]:
    store = OrderStore()
    bus = EventBus()
    bus.subscribe(OrderPlaced, SendConfirmation())

    mediator = HandlerMediator(middlewares=[timing])
    mediator.register_handler(PlaceOrder, PlaceOrderHandler(store, bus))
    mediator.register_handler(GetOrder, GetOrderHandler(store))
    return mediator, bus


async def main() -> None:
    mediator, bus = build()

    await mediator.send(PlaceOrder(order_id=1, item="book", quantity=2))
    order = await mediator.send(GetOrder(order_id=1))  # typed as dict[str, Any]
    print(f"order 1: {order['quantity']} x {order['item']}")

    await bus.shutdown()  # let background event handlers finish


if __name__ == "__main__":
    asyncio.run(main())
```

Running it prints something like:

```text
PlaceOrder: 0.02 ms
GetOrder: 0.01 ms
order 1: 2 x book
confirmation sent for order 1
```

What happened:

1. `send(PlaceOrder(...))` went through the `timing` middleware to `PlaceOrderHandler`, which stored the order and published `OrderPlaced`. `publish` returned at once: the event handler runs in the background.
2. `send(GetOrder(...))` returned the handler's result. Type checkers know it is a `dict[str, Any]` because `GetOrder` is a `Query[dict[str, Any]]`.
3. `bus.shutdown()` waited for `SendConfirmation` before the program ended.

Registering a handler for the wrong message type, or sending a message nobody handles, fails with a clear error: see [Errors and Logging](errors.md).

## Next Steps

- [Usage Guide](usage.md): every feature in detail: registration, middleware, unit of work and transactions, pipelines, the event bus and its limits.
- [Testing](testing.md): how to test handlers, transactions and events.
- [Integration Recipe](recipes.md): wiring PyLine into a FastAPI and SQLAlchemy application.
- [Architecture](architecture.md): the design decisions behind it.
- [API Reference](api.md): every class and function.
