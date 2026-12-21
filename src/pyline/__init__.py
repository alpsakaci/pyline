from .command import Command, CommandHandler
from .query import Query, QueryResult, QueryHandler
from .middleware import Middleware, CallNext, Message
from .handler_mediator import HandlerMediator
from .base_event import BaseEvent
from .event_handler import EventHandler
from .event_bus import EventBus
from .exceptions import (
    PyLineError,
    EventBusError,
    HandlerNotFoundError,
    IncompatibleHandlerError,
    NoActiveUnitOfWorkError,
    PipelineError,
)
from .unit_of_work import UnitOfWork

__version__ = "4.0.0"

__all__ = [
    "BaseEvent",
    "CallNext",
    "Command",
    "CommandHandler",
    "EventBus",
    "EventBusError",
    "EventHandler",
    "HandlerMediator",
    "HandlerNotFoundError",
    "IncompatibleHandlerError",
    "Message",
    "Middleware",
    "NoActiveUnitOfWorkError",
    "PipelineError",
    "PyLineError",
    "Query",
    "QueryHandler",
    "QueryResult",
    "UnitOfWork",
    "event_bus",
    "mediator",
]

mediator = HandlerMediator()
event_bus = EventBus()
