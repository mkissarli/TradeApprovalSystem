from abc import ABC, abstractmethod
from typing import Generic, TypeVar, Optional, List

T = TypeVar("T")
K = TypeVar("K")


class Repository(ABC, Generic[T, K]):
    """Generic Port for data storage."""

    @abstractmethod
    def add(self, entity: T) -> None:
        """Insert a new entity."""
        pass

    @abstractmethod
    def save(self, entity: T) -> None:
        """Update an existing entity."""
        pass

    @abstractmethod
    def get(self, id: K) -> Optional[T]:
        """Retrieve an entity by its ID."""
        pass

    @abstractmethod
    def get_or_raise(self, id: K) -> T:
        """Retrieve an entity by its ID or raise EntityNotFoundError."""
        pass

    @abstractmethod
    def list_all(self) -> List[T]:
        """Retrieve all entities."""
        pass
