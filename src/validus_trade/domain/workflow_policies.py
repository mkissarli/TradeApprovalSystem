from validus_trade.domain.exceptions import UnauthorizedActionError
from validus_trade.domain.models import Trade, User


def must_be_requester_for_submit(user: User, trade: Trade) -> None:
    if user.user_id != trade.requester_id:
        raise UnauthorizedActionError(
            "Only the original requester can submit the draft."
        )


def must_be_requester_for_reapproval(user: User, trade: Trade) -> None:
    if user.user_id != trade.requester_id:
        raise UnauthorizedActionError(
            "Only the original requester can reapprove an updated trade."
        )


def must_be_approver_not_requester(user: User, trade: Trade) -> None:
    if not user.is_approver:
        raise UnauthorizedActionError(
            f"User '{user.user_id}' does not have approver privileges."
        )
    if user.user_id == trade.requester_id:
        raise UnauthorizedActionError(
            f"Requester {user.user_id} cannot approve their own trade."
        )


def must_be_requester_or_approver(user: User, trade: Trade) -> None:
    if user.user_id != trade.requester_id and not user.is_approver:
        raise UnauthorizedActionError(
            "Only the requester or an approver can perform this action."
        )
