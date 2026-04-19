from dataclasses import dataclass
from typing import Callable, Optional

from validus_trade.domain.exceptions import TradeValidationError
from validus_trade.domain.models import (
    ExecutionDetails,
    Trade,
    TradeAction,
    TradeDetails,
    TradeState,
    User,
)
from validus_trade.domain.workflow_policies import (
    must_be_approver_not_requester,
    must_be_requester_for_reapproval,
    must_be_requester_for_submit,
    must_be_requester_or_approver,
)


@dataclass(frozen=True)
class TransitionUpdate:
    details: Optional[TradeDetails] = None
    execution_details: Optional[ExecutionDetails] = None


@dataclass(frozen=True)
class TransitionRule:
    from_states: frozenset[TradeState]
    to_state: TradeState
    actor_policy: Callable[[User, Trade], None]
    mutation: Optional[Callable[[Trade, dict], TransitionUpdate]] = None


def apply_trade_update(trade: Trade, payload: dict) -> TransitionUpdate:
    updated_details = payload.get("updated_details")
    if not isinstance(updated_details, TradeDetails):
        raise TradeValidationError("Updating a trade requires valid trade details.")
    return TransitionUpdate(details=updated_details)


def apply_final_strike(trade: Trade, payload: dict) -> TransitionUpdate:
    final_strike = payload.get("final_strike")
    if final_strike is None:
        raise TradeValidationError(
            "Booking requires execution confirmation via a final strike."
        )

    return TransitionUpdate(
        execution_details=ExecutionDetails.model_validate({"strike": final_strike})
    )


RULES: dict[TradeAction, TransitionRule] = {
    TradeAction.SUBMIT: TransitionRule(
        from_states=frozenset({TradeState.DRAFT}),
        to_state=TradeState.PENDING_APPROVAL,
        actor_policy=must_be_requester_for_submit,
    ),
    TradeAction.ACCEPT: TransitionRule(
        from_states=frozenset({TradeState.PENDING_APPROVAL}),
        to_state=TradeState.APPROVED,
        actor_policy=must_be_approver_not_requester,
    ),
    TradeAction.UPDATE: TransitionRule(
        from_states=frozenset({TradeState.PENDING_APPROVAL}),
        to_state=TradeState.NEEDS_REAPPROVAL,
        actor_policy=must_be_approver_not_requester,
        mutation=apply_trade_update,
    ),
    TradeAction.APPROVE: TransitionRule(
        from_states=frozenset({TradeState.NEEDS_REAPPROVAL}),
        to_state=TradeState.APPROVED,
        actor_policy=must_be_requester_for_reapproval,
    ),
    TradeAction.CANCEL: TransitionRule(
        from_states=frozenset(
            {
                TradeState.PENDING_APPROVAL,
                TradeState.NEEDS_REAPPROVAL,
                TradeState.APPROVED,
                TradeState.SENT_TO_COUNTERPARTY,
            }
        ),
        to_state=TradeState.CANCELLED,
        actor_policy=must_be_requester_or_approver,
    ),
    TradeAction.SEND_TO_EXECUTE: TransitionRule(
        from_states=frozenset({TradeState.APPROVED}),
        to_state=TradeState.SENT_TO_COUNTERPARTY,
        actor_policy=must_be_approver_not_requester,
    ),
    TradeAction.BOOK: TransitionRule(
        from_states=frozenset({TradeState.SENT_TO_COUNTERPARTY}),
        to_state=TradeState.EXECUTED,
        actor_policy=must_be_requester_or_approver,
        mutation=apply_final_strike,
    ),
}
