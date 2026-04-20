from datetime import date, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from validus_trade.adapters.in_memory_repository import InMemoryRepository
from validus_trade.application.trade_workflow_engine import TradeWorkflowEngine
from validus_trade.domain.exceptions import (
    EntityNotFoundError,
    HistoryVersionError,
    InvalidTransitionError,
    TradeValidationError,
    UnauthorizedActionError,
)
from validus_trade.domain.models import (
    CurrencyCode,
    Trade,
    TradeAction,
    TradeDetails,
    TradeDirection,
    TradeState,
    User,
)


def _build_trade_to_state(
    engine: TradeWorkflowEngine,
    requester: User,
    approver: User,
    valid_details: TradeDetails,
    target_state: TradeState,
) -> Trade:
    trade = engine.create_draft(requester.user_id, valid_details)
    if target_state == TradeState.DRAFT:
        return trade

    trade = engine.submit(trade.trade_id, requester.user_id)
    if target_state == TradeState.PENDING_APPROVAL:
        return trade

    if target_state == TradeState.NEEDS_REAPPROVAL:
        updated_details = valid_details.model_copy(
            update={"notional_amount": Decimal("1200000")}
        )
        return engine.update(trade.trade_id, approver.user_id, updated_details)

    trade = engine.approve(trade.trade_id, approver.user_id)
    if target_state == TradeState.APPROVED:
        return trade

    trade = engine.send_to_execute(trade.trade_id, approver.user_id)
    if target_state == TradeState.SENT_TO_COUNTERPARTY:
        return trade

    if target_state == TradeState.EXECUTED:
        return engine.book(trade.trade_id, requester.user_id, final_strike="1.1500")

    raise ValueError(f"Unsupported target state for test setup: {target_state}")


@pytest.fixture
def trade_repo():
    return InMemoryRepository[Trade, object](
        target_type=Trade, id_extractor=lambda t: t.trade_id
    )


@pytest.fixture
def user_repo():
    return InMemoryRepository[User, str](
        target_type=User, id_extractor=lambda u: u.user_id
    )


@pytest.fixture
def engine(trade_repo, user_repo):
    return TradeWorkflowEngine(trade_repo, user_repo)


@pytest.fixture
def requester(user_repo):
    user = User(user_id="User1", is_approver=False)
    user_repo.add(user)
    return user


@pytest.fixture
def approver(user_repo):
    user = User(user_id="User2", is_approver=True)
    user_repo.add(user)
    return user


@pytest.fixture
def outsider(user_repo):
    user = User(user_id="User4", is_approver=False)
    user_repo.add(user)
    return user


@pytest.fixture
def valid_details():
    today = date.today()
    return TradeDetails(
        trading_entity="Entity A",
        counterparty="Bank B",
        direction=TradeDirection.BUY,
        notional_currency="EUR",
        notional_amount=Decimal("1000000"),
        underlying={"EUR", "USD"},
        trade_date=today,
        value_date=today + timedelta(days=1),
        delivery_date=today + timedelta(days=2),
    )


class TestTradeDetails:
    def test_validation(self):
        today = date.today()
        valid = TradeDetails(
            trading_entity="A",
            counterparty="B",
            direction=TradeDirection.BUY,
            notional_currency="EUR",
            notional_amount=Decimal("1000"),
            underlying={"EUR"},
            trade_date=today,
            value_date=today,
            delivery_date=today,
        )
        assert valid.notional_currency is CurrencyCode.EUR
        assert valid.underlying == {CurrencyCode.EUR}

        with pytest.raises(TradeValidationError, match="Dates must follow"):
            TradeDetails(
                trading_entity="A",
                counterparty="B",
                direction=TradeDirection.BUY,
                notional_currency="EUR",
                notional_amount=Decimal("1000"),
                underlying={"EUR"},
                trade_date=today,
                value_date=today - timedelta(days=1),
                delivery_date=today,
            )

        with pytest.raises(
            TradeValidationError,
            match="Notional currency must be one of the underlying currencies",
        ):
            TradeDetails(
                trading_entity="A",
                counterparty="B",
                direction=TradeDirection.BUY,
                notional_currency="GBP",
                notional_amount=Decimal("1000"),
                underlying={"EUR", "USD"},
                trade_date=today,
                value_date=today,
                delivery_date=today,
            )

        with pytest.raises(
            TradeValidationError, match="booking an executed trade"
        ):
            TradeDetails(
                trading_entity="A",
                counterparty="B",
                direction=TradeDirection.BUY,
                notional_currency="EUR",
                notional_amount=Decimal("1000"),
                underlying={"EUR", "USD"},
                trade_date=today,
                value_date=today,
                delivery_date=today,
                strike=Decimal("1.1500"),
            )

        with pytest.raises(ValidationError, match="EUR"):
            TradeDetails(
                trading_entity="A",
                counterparty="B",
                direction=TradeDirection.BUY,
                notional_currency="ZZZ",
                notional_amount=Decimal("1000"),
                underlying={"EUR", "USD"},
                trade_date=today,
                value_date=today,
                delivery_date=today,
            )


class TestTradeWorkflowEngine:
    def test_submit_and_approve(self, engine, requester, approver, valid_details):
        trade = engine.create_draft(requester.user_id, valid_details)
        assert trade.state == TradeState.DRAFT

        trade = engine.submit(trade.trade_id, requester.user_id)
        assert trade.state == TradeState.PENDING_APPROVAL

        trade = engine.approve(trade.trade_id, approver.user_id)
        assert trade.state == TradeState.APPROVED
        assert trade.history[-1].action == TradeAction.APPROVE

    def test_accept_is_alias_for_approve(
        self, engine, requester, approver, valid_details
    ):
        trade = engine.create_draft(requester.user_id, valid_details)
        trade = engine.submit(trade.trade_id, requester.user_id)

        trade = engine.accept(trade.trade_id, approver.user_id)

        assert trade.state == TradeState.APPROVED
        assert trade.history[-1].action == TradeAction.APPROVE

    def test_update_and_reapprove(self, engine, requester, approver, valid_details):
        trade = _build_trade_to_state(
            engine,
            requester,
            approver,
            valid_details,
            TradeState.PENDING_APPROVAL,
        )

        updated_details = valid_details.model_copy(
            update={"notional_amount": Decimal("1200000")}
        )
        trade = engine.update(trade.trade_id, approver.user_id, updated_details)
        assert trade.state == TradeState.NEEDS_REAPPROVAL
        assert trade.details.notional_amount == Decimal("1200000")

        trade = engine.approve(trade.trade_id, requester.user_id)
        assert trade.state == TradeState.APPROVED

    def test_accept_alias_supports_reapproval(
        self, engine, requester, approver, valid_details
    ):
        trade = _build_trade_to_state(
            engine,
            requester,
            approver,
            valid_details,
            TradeState.PENDING_APPROVAL,
        )

        updated_details = valid_details.model_copy(
            update={"notional_amount": Decimal("1200000")}
        )
        trade = engine.update(trade.trade_id, approver.user_id, updated_details)

        trade = engine.accept(trade.trade_id, requester.user_id)

        assert trade.state == TradeState.APPROVED
        assert trade.history[-1].action == TradeAction.APPROVE

    def test_execution(self, engine, requester, approver, valid_details):
        trade = _build_trade_to_state(
            engine,
            requester,
            approver,
            valid_details,
            TradeState.APPROVED,
        )

        trade = engine.send_to_execute(trade.trade_id, approver.user_id)
        assert trade.state == TradeState.SENT_TO_COUNTERPARTY

        trade = engine.book(trade.trade_id, requester.user_id, final_strike="1.1500")
        assert trade.state == TradeState.EXECUTED
        assert trade.execution_details is not None
        assert trade.execution_details.strike == Decimal("1.1500")

    def test_booking_requires_execution_confirmation(
        self, engine, requester, approver, valid_details
    ):
        trade = _build_trade_to_state(
            engine,
            requester,
            approver,
            valid_details,
            TradeState.SENT_TO_COUNTERPARTY,
        )

        with pytest.raises(TradeValidationError, match="confirmation|strike"):
            engine.book(trade.trade_id, requester.user_id)

    def test_authorization_self_approval(self, engine, user_repo, valid_details):
        self_approver = User(user_id="User3", is_approver=True)
        user_repo.add(self_approver)

        trade = engine.create_draft(self_approver.user_id, valid_details)
        trade = engine.submit(trade.trade_id, self_approver.user_id)

        with pytest.raises(
            UnauthorizedActionError, match="cannot approve their own trade"
        ):
            engine.accept(trade.trade_id, self_approver.user_id)

    def test_authorization_non_approver(self, engine, requester, valid_details):
        trade = engine.create_draft(requester.user_id, valid_details)
        trade = engine.submit(trade.trade_id, requester.user_id)

        with pytest.raises(
            UnauthorizedActionError, match="does not have approver privileges"
        ):
            engine.update(trade.trade_id, requester.user_id, valid_details)

    @pytest.mark.parametrize(
        ("action_name", "kwargs"),
        [
            ("submit", {}),
            ("accept", {}),
            ("approve", {}),
            ("update", {"updated_details": None}),
            ("cancel", {}),
            ("send_to_execute", {}),
            ("book", {"final_strike": "1.1500"}),
        ],
    )
    def test_missing_trade_ids_raise_not_found(
        self,
        engine,
        requester,
        action_name,
        kwargs,
    ):
        with pytest.raises(EntityNotFoundError, match="Trade with ID"):
            getattr(engine, action_name)(
                "00000000-0000-0000-0000-000000000000", requester.user_id, **kwargs
            )

    @pytest.mark.parametrize(
        ("action_name", "kwargs"),
        [
            ("submit", {}),
            ("accept", {}),
            ("approve", {}),
            ("update", {"updated_details": None}),
            ("cancel", {}),
            ("send_to_execute", {}),
            ("book", {"final_strike": "1.1500"}),
        ],
    )
    def test_missing_user_ids_raise_not_found(
        self,
        engine,
        requester,
        approver,
        valid_details,
        action_name,
        kwargs,
    ):
        trade = _build_trade_to_state(
            engine, requester, approver, valid_details, TradeState.SENT_TO_COUNTERPARTY
        )

        with pytest.raises(EntityNotFoundError, match="User with ID"):
            getattr(engine, action_name)(trade.trade_id, "MissingUser", **kwargs)

    @pytest.mark.parametrize(
        ("state", "actor"),
        [
            (TradeState.PENDING_APPROVAL, "requester"),
            (TradeState.PENDING_APPROVAL, "approver"),
            (TradeState.NEEDS_REAPPROVAL, "requester"),
            (TradeState.APPROVED, "approver"),
            (TradeState.SENT_TO_COUNTERPARTY, "requester"),
        ],
    )
    def test_cancel_allowed_states(
        self, engine, requester, approver, valid_details, state, actor
    ):
        trade = _build_trade_to_state(engine, requester, approver, valid_details, state)
        user_id = requester.user_id if actor == "requester" else approver.user_id

        trade = engine.cancel(trade.trade_id, user_id)

        assert trade.state == TradeState.CANCELLED
        assert trade.history[-1].action == TradeAction.CANCEL
        assert trade.history[-1].previous_state == state
        assert trade.history[-1].new_state == TradeState.CANCELLED

    @pytest.mark.parametrize(
        ("state", "action_name", "actor", "kwargs"),
        [
            (TradeState.DRAFT, "accept", "approver", {}),
            (TradeState.DRAFT, "approve", "approver", {}),
            (TradeState.DRAFT, "update", "approver", {"updated_details": None}),
            (TradeState.DRAFT, "cancel", "requester", {}),
            (TradeState.DRAFT, "send_to_execute", "approver", {}),
            (TradeState.DRAFT, "book", "requester", {"final_strike": "1.1500"}),
            (TradeState.PENDING_APPROVAL, "submit", "requester", {}),
            (TradeState.PENDING_APPROVAL, "send_to_execute", "approver", {}),
            (
                TradeState.PENDING_APPROVAL,
                "book",
                "requester",
                {"final_strike": "1.1500"},
            ),
            (TradeState.NEEDS_REAPPROVAL, "submit", "requester", {}),
            (
                TradeState.NEEDS_REAPPROVAL,
                "update",
                "approver",
                {"updated_details": None},
            ),
            (TradeState.NEEDS_REAPPROVAL, "send_to_execute", "approver", {}),
            (
                TradeState.NEEDS_REAPPROVAL,
                "book",
                "requester",
                {"final_strike": "1.1500"},
            ),
            (TradeState.APPROVED, "submit", "requester", {}),
            (TradeState.APPROVED, "accept", "approver", {}),
            (TradeState.APPROVED, "approve", "approver", {}),
            (TradeState.APPROVED, "update", "approver", {"updated_details": None}),
            (TradeState.APPROVED, "book", "requester", {"final_strike": "1.1500"}),
            (TradeState.SENT_TO_COUNTERPARTY, "submit", "requester", {}),
            (TradeState.SENT_TO_COUNTERPARTY, "accept", "approver", {}),
            (TradeState.SENT_TO_COUNTERPARTY, "approve", "approver", {}),
            (
                TradeState.SENT_TO_COUNTERPARTY,
                "update",
                "approver",
                {"updated_details": None},
            ),
            (TradeState.SENT_TO_COUNTERPARTY, "send_to_execute", "approver", {}),
            (TradeState.EXECUTED, "cancel", "requester", {}),
            (TradeState.EXECUTED, "submit", "requester", {}),
        ],
    )
    def test_invalid_transitions_matrix(
        self,
        engine,
        requester,
        approver,
        valid_details,
        state,
        action_name,
        actor,
        kwargs,
    ):
        trade = _build_trade_to_state(engine, requester, approver, valid_details, state)
        user_id = requester.user_id if actor == "requester" else approver.user_id

        with pytest.raises(InvalidTransitionError):
            getattr(engine, action_name)(trade.trade_id, user_id, **kwargs)

    @pytest.mark.parametrize(
        ("action_name", "actor", "kwargs", "message"),
        [
            (
                "submit",
                "approver",
                {},
                "Only the original requester can submit the draft",
            ),
            ("accept", "requester", {}, "does not have approver privileges"),
            ("approve", "requester", {}, "does not have approver privileges"),
            ("send_to_execute", "requester", {}, "does not have approver privileges"),
            (
                "cancel",
                "outsider",
                {},
                "Only the requester or an approver can perform this action",
            ),
            (
                "book",
                "outsider",
                {"final_strike": "1.1500"},
                "Only the requester or an approver can perform this action",
            ),
            (
                "approve",
                "approver",
                {},
                "Only the original requester can reapprove an updated trade",
            ),
        ],
    )
    def test_authorization_rules_table_driven(
        self,
        engine,
        requester,
        approver,
        outsider,
        valid_details,
        action_name,
        actor,
        kwargs,
        message,
    ):
        users = {
            "requester": requester,
            "approver": approver,
            "outsider": outsider,
        }

        trade = engine.create_draft(requester.user_id, valid_details)
        if action_name != "submit":
            trade = engine.submit(trade.trade_id, requester.user_id)
        if action_name in {"send_to_execute", "book"}:
            trade = engine.approve(trade.trade_id, approver.user_id)
        if action_name == "book":
            trade = engine.send_to_execute(trade.trade_id, approver.user_id)
        if action_name == "approve" and actor == "approver" and kwargs == {}:
            updated_details = valid_details.model_copy(
                update={"notional_amount": Decimal("1200000")}
            )
            trade = engine.update(trade.trade_id, approver.user_id, updated_details)

        with pytest.raises(UnauthorizedActionError, match=message):
            getattr(engine, action_name)(trade.trade_id, users[actor].user_id, **kwargs)


class TestTradeHistory:
    def test_viewing_history_and_differences(
        self, engine, requester, approver, valid_details
    ):
        trade = engine.create_draft(requester.user_id, valid_details)
        trade = engine.submit(trade.trade_id, requester.user_id)

        updated_details = valid_details.model_copy(
            update={"notional_amount": Decimal("1200000")}
        )
        trade = engine.update(trade.trade_id, approver.user_id, updated_details)

        history = trade.get_tabular_history()
        assert len(history) == 3
        assert history[0]["action"] == TradeAction.CREATE
        assert history[0]["user_id"] == requester.user_id
        assert history[0]["previous_state"] == TradeState.DRAFT
        assert history[0]["new_state"] == TradeState.DRAFT
        assert history[0]["timestamp"] > 0
        assert history[1]["action"] == TradeAction.SUBMIT
        assert history[1]["user_id"] == requester.user_id
        assert history[1]["previous_state"] == TradeState.DRAFT
        assert history[1]["new_state"] == TradeState.PENDING_APPROVAL
        assert history[1]["timestamp"] >= history[0]["timestamp"]
        assert history[2]["action"] == TradeAction.UPDATE
        assert history[2]["user_id"] == approver.user_id
        assert history[2]["previous_state"] == TradeState.PENDING_APPROVAL
        assert history[2]["new_state"] == TradeState.NEEDS_REAPPROVAL
        assert history[2]["timestamp"] >= history[1]["timestamp"]

        diffs = trade.get_trade_differences(0, 2)
        assert diffs["notional_amount"] == (Decimal("1000000"), Decimal("1200000"))
        assert "trading_entity" not in diffs

    def test_get_details_at_version_returns_initial_and_updated_snapshots(
        self,
        engine,
        requester,
        approver,
        valid_details,
    ):
        trade = engine.create_draft(requester.user_id, valid_details)
        trade = engine.submit(trade.trade_id, requester.user_id)

        updated_details = valid_details.model_copy(
            update={"notional_amount": Decimal("1200000")}
        )
        trade = engine.update(trade.trade_id, approver.user_id, updated_details)

        initial_snapshot = trade.get_details_at_version(0)
        unchanged_snapshot = trade.get_details_at_version(1)
        updated_snapshot = trade.get_details_at_version(2)

        assert initial_snapshot.notional_amount == Decimal("1000000")
        assert unchanged_snapshot.notional_amount == Decimal("1000000")
        assert updated_snapshot.notional_amount == Decimal("1200000")

    def test_get_details_at_version_returns_latest_executed_snapshot(
        self,
        engine,
        requester,
        approver,
        valid_details,
    ):
        trade = _build_trade_to_state(
            engine,
            requester,
            approver,
            valid_details,
            TradeState.EXECUTED,
        )

        latest_snapshot = trade.get_details_at_version(len(trade.history) - 1)

        assert latest_snapshot.strike == Decimal("1.1500")

    @pytest.mark.parametrize("version", [-1, 99])
    def test_get_details_at_version_rejects_invalid_versions(
        self,
        engine,
        requester,
        approver,
        valid_details,
        version,
    ):
        trade = _build_trade_to_state(
            engine,
            requester,
            approver,
            valid_details,
            TradeState.DRAFT,
        )

        with pytest.raises(HistoryVersionError, match="out of range"):
            trade.get_details_at_version(version)
