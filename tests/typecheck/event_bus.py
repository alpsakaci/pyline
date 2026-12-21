"""
Checked by tests/test_typecheck.py with `mypy --strict`, never imported.

A line ending in `# E: <code>` must produce exactly that mypy error. A wrong
pairing is reported as "Cannot infer value of type parameter ..." [misc].
"""
from dataclasses import dataclass

from pyline import BaseEvent, EventBus, EventHandler


@dataclass(frozen=True, kw_only=True)
class UserCreated(BaseEvent):
    user_id: int


@dataclass(frozen=True, kw_only=True)
class AdminCreated(UserCreated):
    pass


@dataclass(frozen=True, kw_only=True)
class OrderPlaced(BaseEvent):
    order_id: int


class SendWelcome(EventHandler[UserCreated]):
    async def handle(self, event: UserCreated) -> None:
        print(event.user_id)


class LogAll(EventHandler[BaseEvent]):
    async def handle(self, event: BaseEvent) -> None:
        print(event.event_id)


bus = EventBus()

# Matching type, a subclass of it, and a base-class handler: accepted.
bus.subscribe(UserCreated, SendWelcome())
bus.subscribe(AdminCreated, SendWelcome())
bus.subscribe(BaseEvent, LogAll())
bus.subscribe(OrderPlaced, LogAll())

# A handler for another event, or for a subclass subscribed to its base: rejected.
bus.subscribe(OrderPlaced, SendWelcome())  # E: misc
bus.subscribe(BaseEvent, SendWelcome())  # E: misc
