from typing import Dict, List, Optional, Generic, TypeVar, Callable

from validus_trade.domain.exceptions import EntityNotFoundError
from validus_trade.ports.repository import Repository

T = TypeVar("T")
K = TypeVar("K")


class InMemoryRepository(Repository[T, K], Generic[T, K]):
    """Generic Adapter for in-memory storage."""

    def __init__(self, target_type: type, id_extractor: Callable[[T], K]):
        self._store: Dict[K, T] = {}
        self._target_type = target_type
        self._id_extractor = id_extractor

    def add(self, entity: T) -> None:
        key = self._id_extractor(entity)
        if key in self._store:
            raise ValueError(
                f"{self._target_type.__name__} with ID '{key}' already exists."
            )
        self._store[key] = entity

    def save(self, entity: T) -> None:
        key = self._id_extractor(entity)
        self._store[key] = entity

    def get(self, id: K) -> Optional[T]:
        return self._store.get(id)

    def get_or_raise(self, id: K) -> T:
        entity = self._store.get(id)
        if not entity:
            raise EntityNotFoundError(
                f"{self._target_type.__name__} with ID '{id}' not found."
            )
        return entity

    def list_all(self) -> List[T]:
        return list(self._store.values())
