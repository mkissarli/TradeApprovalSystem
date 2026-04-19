from typing import Any


class TradeDomainError(Exception):
    """Base exception for all Trade domain errors."""

    pass


class EntityNotFoundError(TradeDomainError):
    """Raised when an entity is not found in a repository."""

    pass


class InvalidTransitionError(TradeDomainError):
    """Raised when an attempted state transition is not allowed."""

    def __init__(self, current_state: Any, action: Any) -> None:
        super().__init__(f"Invalid action '{action}' from state '{current_state}'.")
        self.current_state = current_state
        self.action = action


class UnauthorizedActionError(TradeDomainError):
    """Raised when a user is not authorized to perform an action."""

    pass


class TradeValidationError(TradeDomainError):
    """Raised when trade details violate business rules."""

    pass


class HistoryVersionError(TradeDomainError):
    """Raised when a requested trade history version is invalid."""

    pass
