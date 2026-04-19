import time
import uuid
from typing import Optional

from validus_trade.domain.exceptions import InvalidTransitionError
from validus_trade.domain.models import (
    AuditRecord,
    Trade,
    TradeAction,
    TradeDetails,
    TradeSnapshot,
    TradeState,
    User,
)
from validus_trade.domain.workflow_rules import RULES, TransitionUpdate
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
        transition_update: Optional[TransitionUpdate] = None,
    ) -> Trade:
        updated_details = (
            transition_update.details
            if transition_update is not None and transition_update.details is not None
            else trade.details
        )
        updated_execution_details = (
            transition_update.execution_details
            if transition_update is not None
            and transition_update.execution_details is not None
            else trade.execution_details
        )
        details_snapshot = (
            TradeSnapshot.from_trade(updated_details, updated_execution_details)
            if transition_update is not None
            else None
        )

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
                "details": updated_details,
                "execution_details": updated_execution_details,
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
        transition_update = rule.mutation(trade, payload) if rule.mutation else None
        return self._record_transition(trade, action, rule.to_state, user, transition_update)

    def create_draft(self, requester_id: str, details: TradeDetails) -> Trade:
        """Create a new trade in Draft state."""
        requester = self._user_repo.get_or_raise(requester_id)
        audit = AuditRecord(
            action=TradeAction.CREATE,
            user_id=requester.user_id,
            timestamp=time.time(),
            previous_state=TradeState.DRAFT,
            new_state=TradeState.DRAFT,
            details_snapshot=TradeSnapshot.from_trade(details),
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

    # There's also some weirdness around `Approve` and `Accept`. I've made them two 
    # seperate actions. `Approve` is used when a user is reapproving a trade, and 
    # `Accept` is used when a user is accepting a trade for the first time, based 
    # on the `State Transition` table. The `Example Scenarios` actually use 
    # `Approve` for both. Its easy to make these both represent the same thing. 
    def accept(self, trade_id: uuid.UUID, user_id: str) -> Trade:
        """Accept a submitted trade as the approver."""
        return self._perform(trade_id, user_id, TradeAction.ACCEPT)

    def approve(self, trade_id: uuid.UUID, user_id: str) -> Trade:
        """Reapprove an updated trade as the original requester."""
        return self._perform(trade_id, user_id, TradeAction.APPROVE)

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
