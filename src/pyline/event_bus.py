import asyncio
import inspect
import logging
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Type
from .base_event import BaseEvent
from .event_handler import EventHandler, TEvent
from .exceptions import EventBusError, IncompatibleHandlerError
from .middleware import EventCallNext, EventMiddleware
from .outbox import OutboxStore
from .unit_of_work import UnitOfWork
from ._generics import declared_message_type

logger = logging.getLogger(__name__)

EventErrorHandler = Callable[[BaseEvent, EventHandler[Any], Exception], Awaitable[None] | None]
"""
Called with the event, the handler and the exception when an event handler
raises. May be a plain function or an async one.
"""

class EventBus:
    """
    Background event bus implementation using the Publish/Subscribe pattern.
    
    Allows multiple handlers to subscribe to the same event type. Events are 
    dispatched asynchronously without blocking the main execution flow.

    After `shutdown()` the bus is closed: `publish` logs a warning and drops the
    event. `start()` opens it again (subscriptions are kept).

    Args:
        on_error: Called when an event handler raises, after the error is
            logged: to count failures, alert, or store the event for a retry.
            An error raised by `on_error` itself is logged too.
        middlewares: Event middlewares wrapped around every handler run. The
            first one is the outermost.
        unit_of_work: When given, an event published inside one of its units
            (from a handler run by `HandlerMediator.send`) is held until the
            unit commits and dropped if it rolls back, so handlers never react
            to changes that did not happen. Outside a unit, events are
            dispatched at once.
        outbox: With `unit_of_work`, an event published inside a unit is
            written to this store inside the same transaction, just before
            it commits, instead of being dispatched; an `OutboxRelay`
            delivers it. Events survive a crash between commit and delivery.
            Outside a unit, events are dispatched at once.

    Raises:
        ValueError: If `outbox` is given without `unit_of_work`.
    """
    def __init__(
        self,
        on_error: EventErrorHandler | None = None,
        *,
        middlewares: Iterable[EventMiddleware] = (),
        unit_of_work: UnitOfWork[Any] | None = None,
        outbox: OutboxStore | None = None,
    ) -> None:
        if outbox is not None and unit_of_work is None:
            raise ValueError(
                "EventBus(outbox=...) needs unit_of_work=...: events are written to the "
                "outbox inside the unit of work's transaction"
            )
        self._subscribers: Dict[Type[BaseEvent], List[EventHandler[Any]]] = {}
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._is_shutting_down: bool = False
        self.on_error: EventErrorHandler | None = on_error
        self.middlewares: list[EventMiddleware] = list(middlewares)
        self.unit_of_work: UnitOfWork[Any] | None = unit_of_work
        self.outbox: OutboxStore | None = outbox
        self._outbox_signal: tuple[asyncio.AbstractEventLoop, asyncio.Event] | None = None

    def add_middleware(self, middleware: EventMiddleware) -> EventMiddleware:
        """
        Appends an event middleware to the chain, inside the ones already added.

        Returns the middleware unchanged, so it can be used as a decorator.

        Args:
            middleware (EventMiddleware): The middleware to add.

        Returns:
            The given middleware.
        """
        self.middlewares.append(middleware)
        return middleware

    @property
    def closed(self) -> bool:
        """True after `shutdown()` was called, until `start()`."""
        return self._is_shutting_down

    def start(self) -> None:
        """
        Opens the bus again after `shutdown()`, so `publish` dispatches events.

        Subscriptions are kept. Calling it on an open bus does nothing.
        """
        self._is_shutting_down = False

    def subscribe(self, event_type: Type[TEvent], handler: EventHandler[TEvent]) -> None:
        """
        Subscribes a handler to an event type and its subclasses.

        The event type and the handler are bound for type checkers: an
        `EventHandler[UserCreated]` can be subscribed to `UserCreated` or a
        subclass of it, an `EventHandler[BaseEvent]` to any event.

        Args:
            event_type (Type[BaseEvent]): The class of the event to listen for.
            handler (EventHandler): The handler instance to register.

        Raises:
            IncompatibleHandlerError: If the handler declares the event type it
                handles (for example `EventHandler[UserCreated]`) and
                `event_type` is not that type or a subclass of it.
        """
        declared = declared_message_type(handler, (EventHandler,))
        if declared is not None and not issubclass(event_type, declared):
            raise IncompatibleHandlerError(
                f"{type(handler).__name__} handles {declared.__name__}, "
                f"cannot be subscribed to {event_type.__name__}"
            )
        self._subscribers.setdefault(event_type, []).append(handler)

    def unsubscribe(self, event_type: Type[BaseEvent], handler: EventHandler[Any]) -> bool:
        """
        Removes a handler subscribed to `event_type`.

        Events already published keep running on it.

        Args:
            event_type (Type[BaseEvent]): The class the handler was subscribed to.
            handler (EventHandler): The subscribed handler instance.

        Returns:
            True if the handler was subscribed and is removed, False otherwise.
        """
        handlers = self._subscribers.get(event_type)
        if not handlers or handler not in handlers:
            return False
        handlers.remove(handler)
        if not handlers:
            del self._subscribers[event_type]
        return True

    def publish(self, event: BaseEvent) -> None:
        """
        Publishes an event to all registered subscribers in the background.
        Supports triggering handlers subscribed to parent classes of the event.

        With a `unit_of_work`, an event published inside one of its units is
        dispatched after the unit commits (and dropped if it rolls back); with
        an `outbox` as well, it is written to the outbox before the commit and
        delivered by an `OutboxRelay`.

        Args:
            event (BaseEvent): The event instance to publish.

        Raises:
            EventBusError: If called without a running event loop (from
                synchronous code or another thread). Raised even when nobody
                subscribes to the event, so the mistake shows up at once.
        """
        if self._is_shutting_down:
            logger.warning(f"Event {event.__class__.__name__} ignored. EventBus is shutting down.")
            return

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            raise EventBusError(
                f"Cannot publish {event.__class__.__name__}: no running event loop. "
                "Call publish from async code running on the event loop."
            ) from None

        unit = self.unit_of_work
        if unit is not None and unit.active:
            outbox = self.outbox
            if outbox is not None:
                unit.before_commit(lambda: outbox.add(event))
                unit.after_commit(lambda: self._outbox_committed().set())
            else:
                unit.after_commit(lambda: self._dispatch(event))
            return
        self._dispatch(event)

    async def deliver(self, event: BaseEvent) -> bool:
        """
        Runs every handler subscribed to the event and waits for them.

        Handlers run concurrently, each in its own task and through the
        event middlewares, as with `publish`; errors are logged and passed to
        `on_error` the same way. Used by `OutboxRelay`; also useful to
        replay an event.

        Args:
            event (BaseEvent): The event to deliver.

        Returns:
            True if every handler succeeded (or none is subscribed); False if
            one raised or the bus is closed (nothing runs then).
        """
        if self._is_shutting_down:
            logger.warning(f"Event {event.__class__.__name__} not delivered. EventBus is shutting down.")
            return False
        results = await asyncio.gather(
            *(self._run_handler(handler, event) for handler in self._handlers_for(event))
        )
        return all(results)

    async def wait_for_outbox(self, timeout: float | None = None) -> bool:
        """
        Waits until a unit of work that wrote events to the outbox commits.

        A commit that happened since the last call counts, so none is missed.
        Used by `OutboxRelay.run` to deliver events without waiting for its
        next pass.

        Args:
            timeout (float, optional): Seconds to wait at most.

        Returns:
            True if such a commit happened, False on timeout.
        """
        committed = self._outbox_committed()
        try:
            await asyncio.wait_for(committed.wait(), timeout)
        except asyncio.TimeoutError:
            return False
        committed.clear()
        return True

    def _outbox_committed(self) -> asyncio.Event:
        """The running loop's signal for outbox commits (an asyncio.Event is bound to one loop)."""
        loop = asyncio.get_running_loop()
        if self._outbox_signal is None or self._outbox_signal[0] is not loop:
            self._outbox_signal = (loop, asyncio.Event())
        return self._outbox_signal[1]

    def _handlers_for(self, event: BaseEvent) -> list[EventHandler[Any]]:
        """The handlers subscribed to the event's class or a base of it, each once."""
        event_type = type(event)
        handlers_to_run: list[EventHandler[Any]] = []
        for registered_type, handlers in self._subscribers.items():
            if issubclass(event_type, registered_type):
                for handler in handlers:
                    if handler not in handlers_to_run:
                        handlers_to_run.append(handler)
        return handlers_to_run

    def _dispatch(self, event: BaseEvent) -> None:
        """Starts one background task per handler subscribed to the event."""
        if self._is_shutting_down:
            logger.warning(f"Event {event.__class__.__name__} ignored. EventBus is shutting down.")
            return

        loop = asyncio.get_running_loop()
        for handler in self._handlers_for(event):
            task = loop.create_task(self._run_handler(handler, event))
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)

    async def shutdown(self, timeout: float | None = None) -> None:
        """
        Initiates a graceful shutdown of the event bus.
        Stops accepting new events and waits for pending ones; with a timeout,
        handlers still running when it expires are cancelled. `start()` opens
        the bus again.
        """
        self._is_shutting_down = True
        await self.wait_for_completion(timeout=timeout)

    async def wait_for_completion(self, timeout: float | None = None) -> None:
        """
        Waits for all pending background tasks to complete.
        Implemented as a 'drain' mechanism to handle nested events.

        Args:
            timeout (float, optional): Maximum total time to wait in seconds.
                                       If None, waits indefinitely.
        """
        if not self._background_tasks:
            return

        loop = asyncio.get_running_loop()
        start_time = loop.time()
        
        while self._background_tasks:
            remaining_timeout = None
            if timeout is not None:
                elapsed = loop.time() - start_time
                remaining_timeout = max(0, timeout - elapsed)
                if remaining_timeout <= 0:
                    break

            logger.info(f"Waiting for {len(self._background_tasks)} background tasks to complete...")
            _, pending = await asyncio.wait(self._background_tasks, timeout=remaining_timeout)
            
            if pending and timeout is not None:
                # If we still have pending tasks and we reached the timeout
                break

        if self._background_tasks:
            logger.warning(
                f"Graceful shutdown timed out. {len(self._background_tasks)} tasks still running. "
                "Cancelling remaining tasks for clean exit..."
            )
            # Explicitly cancel remaining tasks to trigger cleanup logic
            for task in self._background_tasks:
                task.cancel()
            
            # Briefly wait for cancellation to propagate
            await asyncio.gather(*self._background_tasks, return_exceptions=True)
            logger.info("Remaining tasks cancelled.")
        else:
            logger.info("All background tasks completed gracefully.")

    async def _run_handler(self, handler: EventHandler[Any], event: BaseEvent) -> bool:
        """
        Executes a single handler and catches potential errors to prevent 
        the event loop from crashing. Errors are logged, then passed to
        `on_error`. Returns whether the handler succeeded.
        """
        call_next: EventCallNext = handler.handle
        for middleware in reversed(self.middlewares):
            call_next = _link(middleware, call_next)
        try:
            logger.debug(f"Executing handler {handler.__class__.__name__} for event {event.__class__.__name__}")
            await call_next(event)
        except Exception as e:
            logger.error(f"Error in event handler {handler.__class__.__name__}: {str(e)}", exc_info=True)
            if self.on_error is not None:
                await self._report(self.on_error, event, handler, e)
            return False
        return True

    @staticmethod
    async def _report(
        on_error: EventErrorHandler, event: BaseEvent, handler: EventHandler[Any], error: Exception
    ) -> None:
        try:
            result = on_error(event, handler, error)
            if inspect.isawaitable(result):
                await result
        except Exception:
            logger.error(
                f"Error in on_error while reporting {type(error).__name__} "
                f"from {handler.__class__.__name__}",
                exc_info=True,
            )


def _link(middleware: EventMiddleware, call_next: EventCallNext) -> EventCallNext:
    """Binds an event middleware to the rest of the chain."""
    async def step(event: BaseEvent) -> None:
        await middleware(event, call_next)
    return step
