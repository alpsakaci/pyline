from abc import ABC, abstractmethod
from typing import Generic, TypeVar


class Command(ABC):
    """Abstract base class for all commands."""
    pass


TCommand = TypeVar("TCommand", bound=Command)


class CommandHandler(Generic[TCommand], ABC):
    """
    Abstract base class for command handlers.

    Parameterize it with the command type it handles, so `handle` can take
    that type directly and still pass strict type checking::

        class CreateUserHandler(CommandHandler[CreateUser]):
            async def handle(self, command: CreateUser) -> None: ...

    A bare `CommandHandler` subclass keeps working (it means
    `CommandHandler[Any]`).
    """

    @abstractmethod
    async def handle(self, command: TCommand) -> None:
        """
        Handles the execution of a command.

        Args:
            command (TCommand): The command to handle.
        """
        pass
