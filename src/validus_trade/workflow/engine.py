import time
import uuid
from typing import Optional

from validus_trade.domain.exceptions import (
    InvalidTransitionError,
    TradeValidationError,
    UnauthorizedActionError,
)
from validus_trade.domain.models import (
    AuditRecord,
    Trade,
    TradeAction,
    TradeDetails,
    TradeState,
    User,
)
from validus_trade.ports.repository import Repository


class TradeWorkflowEngine:
    _TRANSITIONS: dict[TradeState, dict[TradeAction, TradeState]] = {
        TradeState.DRAFT: {
            TradeAction.SUBMIT: TradeState.PENDING_APPROVAL,
        },
        TradeState.PENDING_APPROVAL: {
            TradeAction.ACCEPT: TradeState.APPROVED,
            TradeAction.UPDATE: TradeState.NEEDS_REAPPROVAL,
            TradeAction.CANCEL: TradeState.CANCELLED,
        },
        TradeState.NEEDS_REAPPROVAL: {
            TradeAction.APPROVE: TradeState.APPROVED,
            TradeAction.CANCEL: TradeState.CANCELLED,
        },
        TradeState.APPROVED: {
            TradeAction.SEND_TO_EXECUTE: TradeState.SENT_TO_COUNTERPARTY,
            TradeAction.CANCEL: TradeState.CANCELLED,
        },
        TradeState.SENT_TO_COUNTERPARTY: {
            TradeAction.BOOK: TradeState.EXECUTED,
            TradeAction.CANCEL: TradeState.CANCELLED,
        },
    }

    def __init__(self, trade_repo: Repository[Trade, uuid.UUID], user_repo: Repository[User, str]):
        self._trade_repo = trade_repo
        self._user_repo = user_repo

    def _load_trade_and_user(self, trade_id: uuid.UUID, user_id: str) -> tuple[Trade, User]:
        return self._trade_repo.get_or_raise(trade_id), self._user_repo.get_or_raise(user_id)

    def _next_state(self, trade: Trade, action: TradeAction) -> TradeState:
        target_state = self._TRANSITIONS.get(trade.state, {}).get(action)
        if target_state is None:
            raise InvalidTransitionError(trade.state, action)
        return target_state

    def _transition(
        self,
        trade: Trade,
        action: TradeAction,
        user: User,
        details_snapshot: Optional[TradeDetails] = None,
    ) -> Trade:
        target_state = self._next_state(trade, action)

        audit = AuditRecord(
            action=action,
            user_id=user.user_id,
            timestamp=time.time(),
            previous_state=trade.state,
            new_state=target_state,
            details_snapshot=details_snapshot,
        )

        updated_trade = trade.model_copy(
            update={
                "state": target_state,
                "details": details_snapshot or trade.details,
                "history": [*trade.history, audit],
            }
        )

        self._trade_repo.save(updated_trade)
        return updated_trade

    def _require_requester(self, user: User, trade: Trade, message: str) -> None:
        if user.user_id != trade.requester_id:
            raise UnauthorizedActionError(message)

    def _require_approver(self, user: User) -> None:
        if not user.is_approver:
            raise UnauthorizedActionError(f"User '{user.user_id}' does not have approver privileges.")

    def _require_requester_or_approver(self, user: User, trade: Trade, message: str) -> None:
        if user.user_id != trade.requester_id and not user.is_approver:
            raise UnauthorizedActionError(message)

    def _require_not_requester(self, user: User, trade: Trade) -> None:
        if user.user_id == trade.requester_id:
            raise UnauthorizedActionError(f"Requester {user.user_id} cannot approve their own trade.")

    def create_draft(self, requester_id: str, details: TradeDetails) -> Trade:
        """Create a new trade in Draft state."""
        requester = self._user_repo.get_or_raise(requester_id)
        audit = AuditRecord(
            action=TradeAction.CREATE,
            user_id=requester.user_id,
            timestamp=time.time(),
            previous_state=TradeState.DRAFT,
            new_state=TradeState.DRAFT,
            details_snapshot=details,
        )
        trade = Trade(requester_id=requester.user_id, details=details, state=TradeState.DRAFT, history=[audit])
        self._trade_repo.add(trade)
        return trade

    def submit(self, trade_id: uuid.UUID, user_id: str) -> Trade:
        """Submit a draft for approval."""
        trade, user = self._load_trade_and_user(trade_id, user_id)
        self._require_requester(user, trade, "Only the original requester can submit the draft.")
        return self._transition(trade, TradeAction.SUBMIT, user)

    def approve(self, trade_id: uuid.UUID, user_id: str) -> Trade:
        """Accept a submitted trade or reapprove an updated trade."""
        trade, user = self._load_trade_and_user(trade_id, user_id)

        if trade.state == TradeState.NEEDS_REAPPROVAL:
            self._require_requester(user, trade, "Only the original requester can reapprove an updated trade.")
            action = TradeAction.APPROVE
        else:
            self._require_approver(user)
            self._require_not_requester(user, trade)
            action = TradeAction.ACCEPT

        return self._transition(trade, action, user)

    def update(self, trade_id: uuid.UUID, user_id: str, updated_details: TradeDetails) -> Trade:
        """Approver updates the trade details, sending it back to requester for reapproval."""
        trade, user = self._load_trade_and_user(trade_id, user_id)
        self._require_approver(user)
        self._require_not_requester(user, trade)
        return self._transition(trade, TradeAction.UPDATE, user, details_snapshot=updated_details)

    def cancel(self, trade_id: uuid.UUID, user_id: str) -> Trade:
        """Cancel the trade request."""
        trade, user = self._load_trade_and_user(trade_id, user_id)
        self._require_requester_or_approver(
            user,
            trade,
            "Only the requester or an approver can cancel the trade.",
        )
        return self._transition(trade, TradeAction.CANCEL, user)

    def send_to_execute(self, trade_id: uuid.UUID, user_id: str) -> Trade:
        """Send the approved trade to the counterparty."""
        trade, user = self._load_trade_and_user(trade_id, user_id)
        self._require_approver(user)
        self._require_not_requester(user, trade)
        return self._transition(trade, TradeAction.SEND_TO_EXECUTE, user)

    def book(self, trade_id: uuid.UUID, user_id: str, final_strike: Optional[object] = None) -> Trade:
        """Book the executed trade with execution confirmation."""
        trade, user = self._load_trade_and_user(trade_id, user_id)
        self._require_requester_or_approver(
            user,
            trade,
            "Only the requester or an approver can book the trade.",
        )

        if final_strike is None:
            raise TradeValidationError("Booking requires execution confirmation via a final strike.")

        details_snapshot = TradeDetails.model_validate(
            {**trade.details.model_dump(), "strike": final_strike}
        )
        return self._transition(trade, TradeAction.BOOK, user, details_snapshot=details_snapshot)
