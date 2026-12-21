from abc import ABC, abstractmethod
from typing import Any, Generic, TypeVar

TResult = TypeVar("TResult")
TResult_co = TypeVar("TResult_co", covariant=True)
TQuery = TypeVar("TQuery", bound="Query[Any]")


class Query(Generic[TResult_co], ABC):
    """
    Abstract base class for all queries.

    `TResult_co` is the type the query's handler returns. It is covariant, so a
    `Query[list[str]]` is also a `Query[object]`: `send` can be used where any
    result is accepted, such as inside an f-string or `print`.
    """
    pass


class QueryResult(ABC):
    """Abstract base class for all query results."""
    pass


class QueryHandler(Generic[TQuery, TResult], ABC):
    """Abstract base class for query handlers."""

    @abstractmethod
    async def handle(self, query: TQuery) -> TResult:
        """
        Handles the execution of a query.

        Args:
            query (TQuery): The query to handle.

        Returns:
            TResult: The result of the query.
        """
        pass
