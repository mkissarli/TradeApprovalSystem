import time
import uuid
from typing import Optional

from validus_trade.domain.exceptions import InvalidTransitionError
from validus_trade.domain.models import (
    AuditRecord,
    Trade,
    TradeAction,
    TradeDetails,
    TradeState,
    User,
)
from validus_trade.domain.workflow_rules import RULES
from validus_trade.ports.repository import Repository


class TradeWorkflowEngine:
    def __init__(
        self, trade_repo: Repository[Trade, uuid.UUID], user_repo: Repository[User, str]
    ):
        self._trade_repo = trade_repo
        self._user_repo = user_repo

    def _load_trade_and_user(
        self, trade_id: uuid.UUID, user_id: str
    ) -> tuple[Trade, User]:
        return self._trade_repo.get_or_raise(trade_id), self._user_repo.get_or_raise(
            user_id
        )

    def _record_transition(
        self,
        trade: Trade,
        action: TradeAction,
        target_state: TradeState,
        user: User,
        details_snapshot: Optional[TradeDetails] = None,
    ) -> Trade:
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

    def _perform(
        self, trade_id: uuid.UUID, user_id: str, action: TradeAction, **payload: object
    ) -> Trade:
        trade, user = self._load_trade_and_user(trade_id, user_id)
        rule = RULES.get(action)
        if rule is None or trade.state not in rule.from_states:
            raise InvalidTransitionError(trade.state, action)

        rule.actor_policy(user, trade)
        details_snapshot = rule.mutation(trade, payload) if rule.mutation else None
        return self._record_transition(
            trade, action, rule.to_state, user, details_snapshot
        )

    def _approval_action_for_state(self, trade: Trade) -> TradeAction:
        # The brief distinguishes the initial approver acceptance from the
        # requester's later reapproval after an approver-driven update.
        if trade.state == TradeState.NEEDS_REAPPROVAL:
            return TradeAction.APPROVE
        return TradeAction.ACCEPT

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
        trade = Trade(
            requester_id=requester.user_id,
            details=details,
            state=TradeState.DRAFT,
            history=[audit],
        )
        self._trade_repo.add(trade)
        return trade

    def submit(self, trade_id: uuid.UUID, user_id: str) -> Trade:
        """Submit a draft for approval."""
        return self._perform(trade_id, user_id, TradeAction.SUBMIT)

    def approve(self, trade_id: uuid.UUID, user_id: str) -> Trade:
        """Accept a submitted trade or reapprove an updated trade."""
        trade = self._trade_repo.get_or_raise(trade_id)
        return self._perform(trade_id, user_id, self._approval_action_for_state(trade))

    def update(
        self, trade_id: uuid.UUID, user_id: str, updated_details: TradeDetails
    ) -> Trade:
        """Approver updates the trade details, sending it back to requester for reapproval."""
        return self._perform(
            trade_id, user_id, TradeAction.UPDATE, updated_details=updated_details
        )

    def cancel(self, trade_id: uuid.UUID, user_id: str) -> Trade:
        """Cancel the trade request."""
        return self._perform(trade_id, user_id, TradeAction.CANCEL)

    def send_to_execute(self, trade_id: uuid.UUID, user_id: str) -> Trade:
        """Send the approved trade to the counterparty."""
        return self._perform(trade_id, user_id, TradeAction.SEND_TO_EXECUTE)

    def book(
        self, trade_id: uuid.UUID, user_id: str, final_strike: Optional[object] = None
    ) -> Trade:
        """Book the executed trade with execution confirmation."""
        return self._perform(
            trade_id, user_id, TradeAction.BOOK, final_strike=final_strike
        )
