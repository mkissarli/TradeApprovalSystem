import pytest
from datetime import date, timedelta
from decimal import Decimal

from validus_trade.domain.models import User, TradeDetails, TradeDirection, TradeState, TradeAction, TradeStyle, Trade
from validus_trade.domain.exceptions import TradeValidationError, InvalidTransitionError, UnauthorizedActionError
from validus_trade.adapters.in_memory_repository import InMemoryRepository
from validus_trade.workflow.engine import TradeWorkflowEngine

@pytest.fixture
def trade_repo():
    return InMemoryRepository[Trade, object](target_type=Trade, id_extractor=lambda t: t.trade_id)

@pytest.fixture
def user_repo():
    return InMemoryRepository[User, str](target_type=User, id_extractor=lambda u: u.user_id)

@pytest.fixture
def engine(trade_repo, user_repo):
    return TradeWorkflowEngine(trade_repo, user_repo)

@pytest.fixture
def requester(user_repo):
    u = User(user_id="User1", is_approver=False)
    user_repo.add(u)
    return u

@pytest.fixture
def approver(user_repo):
    u = User(user_id="User2", is_approver=True)
    user_repo.add(u)
    return u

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
        delivery_date=today + timedelta(days=2)
    )

def test_trade_details_validation():
    today = date.today()
    # Test valid
    valid = TradeDetails(
        trading_entity="A", counterparty="B", direction=TradeDirection.BUY,
        notional_currency="EUR", notional_amount=Decimal("1000"), underlying={"EUR"},
        trade_date=today, value_date=today, delivery_date=today
    )
    assert valid.notional_currency == "EUR"

    # Test invalid dates
    with pytest.raises(TradeValidationError, match="Dates must follow"):
        TradeDetails(
            trading_entity="A", counterparty="B", direction=TradeDirection.BUY,
            notional_currency="EUR", notional_amount=Decimal("1000"), underlying={"EUR"},
            trade_date=today, value_date=today - timedelta(days=1), delivery_date=today
        )
    
    # Test invalid currency
    with pytest.raises(TradeValidationError, match="Notional Currency must be part of the Underlying"):
        TradeDetails(
            trading_entity="A", counterparty="B", direction=TradeDirection.BUY,
            notional_currency="GBP", notional_amount=Decimal("1000"), underlying={"EUR", "USD"},
            trade_date=today, value_date=today, delivery_date=today
        )

def test_scenario_1_submit_and_approve(engine, requester, approver, valid_details):
    trade = engine.create_draft(requester.user_id, valid_details)
    assert trade.state == TradeState.DRAFT
    
    trade = engine.submit(trade.trade_id, requester.user_id)
    assert trade.state == TradeState.PENDING_APPROVAL
    
    trade = engine.approve(trade.trade_id, approver.user_id)
    assert trade.state == TradeState.APPROVED

def test_scenario_2_update_and_reapprove(engine, requester, approver, valid_details):
    trade = engine.create_draft(requester.user_id, valid_details)
    trade = engine.submit(trade.trade_id, requester.user_id)
    assert trade.state == TradeState.PENDING_APPROVAL

    # Approver updates
    updated_details = valid_details.model_copy(update={"notional_amount": Decimal("1200000")})
    trade = engine.update(trade.trade_id, approver.user_id, updated_details)
    assert trade.state == TradeState.NEEDS_REAPPROVAL
    assert trade.details.notional_amount == Decimal("1200000")

    # Requester reapproves
    trade = engine.approve(trade.trade_id, requester.user_id)
    assert trade.state == TradeState.APPROVED

def test_scenario_3_execution(engine, requester, approver, valid_details):
    trade = engine.create_draft(requester.user_id, valid_details)
    trade = engine.submit(trade.trade_id, requester.user_id)
    trade = engine.approve(trade.trade_id, approver.user_id)
    
    trade = engine.send_to_execute(trade.trade_id, approver.user_id)
    assert trade.state == TradeState.SENT_TO_COUNTERPARTY

    trade = engine.book(trade.trade_id, requester.user_id, final_strike="1.1500")
    assert trade.state == TradeState.EXECUTED
    assert trade.details.strike == Decimal("1.1500")

def test_booking_requires_execution_confirmation(engine, requester, approver, valid_details):
    trade = engine.create_draft(requester.user_id, valid_details)
    trade = engine.submit(trade.trade_id, requester.user_id)
    trade = engine.approve(trade.trade_id, approver.user_id)
    trade = engine.send_to_execute(trade.trade_id, approver.user_id)

    with pytest.raises(TradeValidationError, match="confirmation|strike"):
        engine.book(trade.trade_id, requester.user_id)

def test_authorization_self_approval(engine, user_repo, valid_details):
    # A user who is an approver tries to approve their own trade
    self_approver = User(user_id="User3", is_approver=True)
    user_repo.add(self_approver)
    
    trade = engine.create_draft(self_approver.user_id, valid_details)
    trade = engine.submit(trade.trade_id, self_approver.user_id)
    
    with pytest.raises(UnauthorizedActionError, match="cannot approve their own trade"):
        engine.approve(trade.trade_id, self_approver.user_id)

def test_authorization_non_approver(engine, requester, valid_details):
    trade = engine.create_draft(requester.user_id, valid_details)
    trade = engine.submit(trade.trade_id, requester.user_id)
    
    # Try to update with non-approver
    with pytest.raises(UnauthorizedActionError, match="does not have approver privileges"):
        engine.update(trade.trade_id, requester.user_id, valid_details)

def test_scenario_4_viewing_history_and_differences(engine, requester, approver, valid_details):
    trade = engine.create_draft(requester.user_id, valid_details)
    trade = engine.submit(trade.trade_id, requester.user_id)
    
    updated_details = valid_details.model_copy(update={"notional_amount": Decimal("1200000")})
    trade = engine.update(trade.trade_id, approver.user_id, updated_details)
    
    history = trade.get_tabular_history()
    assert len(history) == 3
    assert history[0]["action"] == TradeAction.CREATE
    assert history[1]["action"] == TradeAction.SUBMIT
    assert history[2]["action"] == TradeAction.UPDATE
    
    # Version 0 = Create, Version 1 = Submit, Version 2 = Update
    diffs = trade.get_trade_differences(0, 2)
    assert diffs["notional_amount"] == (Decimal("1000000"), Decimal("1200000"))
    assert "trading_entity" not in diffs # Because it didn't change
