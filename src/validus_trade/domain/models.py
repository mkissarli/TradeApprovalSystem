from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Any, Optional, Set
import uuid

from pydantic import BaseModel, Field, model_validator

from validus_trade.domain.currency_codes import CurrencyCode
from validus_trade.domain.exceptions import HistoryVersionError, TradeValidationError


class TradeState(str, Enum):
    DRAFT = "Draft"
    PENDING_APPROVAL = "PendingApproval"
    NEEDS_REAPPROVAL = "NeedsReapproval"
    APPROVED = "Approved"
    SENT_TO_COUNTERPARTY = "SentToCounterparty"
    EXECUTED = "Executed"
    CANCELLED = "Cancelled"


class TradeAction(str, Enum):
    CREATE = "Create"
    SUBMIT = "Submit"
    ACCEPT = "Accept"
    APPROVE = "Approve"
    CANCEL = "Cancel"
    UPDATE = "Update"
    SEND_TO_EXECUTE = "SendToExecute"
    BOOK = "Book"


class TradeStyle(str, Enum):
    FORWARD = "Forward"
    # Future expansion:
    # SPOT = "Spot"
    # OPTION = "Option"
    # SWAP = "Swap"
    # The case study is explicitly scoped to forward contracts, so only Forward
    # is supported by the prototype for now.


class TradeDirection(str, Enum):
    BUY = "Buy"
    SELL = "Sell"


class User(BaseModel):
    user_id: str
    is_approver: bool = False

    model_config = {"frozen": True}


class TradeDetails(BaseModel):
    # It makes sense for these next two attributes to have a proper class/id/model behind them
    # But not for this takehome.
    trading_entity: str
    counterparty: str
    direction: TradeDirection
    style: TradeStyle = (
        TradeStyle.FORWARD
    )  # Explicitly Forward contract as per requirements
    notional_currency: CurrencyCode
    notional_amount: Decimal = Field(gt=0, description="Size of the trade")
    underlying: Set[CurrencyCode]
    trade_date: date
    value_date: date
    delivery_date: date

    model_config = {
        "frozen": True,
        "extra": "forbid",
    }

    @model_validator(mode="before")
    @classmethod
    def reject_execution_only_fields(cls, data: Any) -> Any:
        if isinstance(data, dict) and "strike" in data:
            raise TradeValidationError(
                "Strike can only be recorded when booking an executed trade."
            )
        return data

    @model_validator(mode="after")
    def validate_rules(self) -> "TradeDetails":
        # Rule 1: Trade Date <= Value Date <= Delivery Date
        if not (self.trade_date <= self.value_date <= self.delivery_date):
            raise TradeValidationError(
                "Dates must follow: Trade Date <= Value Date <= Delivery Date"
            )

        # Rule 2: Notional currency must be part of the underlying
        if self.notional_currency not in self.underlying:
            raise TradeValidationError(
                "Notional currency must be one of the underlying currencies."
            )
        return self


class ExecutionDetails(BaseModel):
    strike: Decimal = Field(gt=0, description="Agreed execution rate")

    model_config = {
        "frozen": True,
        "extra": "forbid",
    }


class TradeSnapshot(BaseModel):
    trading_entity: str
    counterparty: str
    direction: TradeDirection
    style: TradeStyle = TradeStyle.FORWARD
    notional_currency: CurrencyCode
    notional_amount: Decimal = Field(gt=0, description="Size of the trade")
    underlying: Set[CurrencyCode]
    trade_date: date
    value_date: date
    delivery_date: date
    strike: Optional[Decimal] = None

    model_config = {
        "frozen": True,
        "extra": "forbid",
    }

    @classmethod
    def from_trade(
        cls,
        details: TradeDetails,
        execution_details: Optional[ExecutionDetails] = None,
    ) -> "TradeSnapshot":
        strike = execution_details.strike if execution_details is not None else None
        return cls(**details.model_dump(), strike=strike)


class AuditRecord(BaseModel):
    action: TradeAction
    user_id: str
    timestamp: float
    previous_state: TradeState
    new_state: TradeState
    details_snapshot: Optional[TradeSnapshot] = (
        None  # Snapshot is recorded when the visible trade data changes.
    )

    model_config = {
        "frozen": True,
        "use_enum_values": True,
    }


class Trade(BaseModel):
    trade_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    requester_id: str
    details: TradeDetails
    execution_details: Optional[ExecutionDetails] = None
    state: TradeState = TradeState.DRAFT

    # Note on Storage: In a NoSQL (MongoDB) context, this list seamlessly maps as an
    # embedded array mapping. In a Relational database (MySQL/SQLAlchemy) context,
    # this maps to a one-to-many relationship referencing a child `trade_audit` table.
    history: list[AuditRecord] = Field(default_factory=list)

    def get_tabular_history(self) -> list[dict[str, Any]]:
        """Returns a list of dicts suitable for tabular display."""
        history_list = []
        for record in self.history:
            history_list.append(
                {
                    "action": record.action,
                    "user_id": record.user_id,
                    "timestamp": record.timestamp,
                    "previous_state": record.previous_state,
                    "new_state": record.new_state,
                }
            )
        return history_list

    def get_details_at_version(self, version: int) -> TradeSnapshot:
        """Return the visible trade snapshot recorded at a specific history version."""
        if version < 0 or version >= len(self.history):
            raise HistoryVersionError(
                f"Version {version} is out of range for trade history of length {len(self.history)}."
            )

        current_snapshot: Optional[dict[str, Any]] = None
        for i in range(version + 1):
            snap = self.history[i].details_snapshot
            if snap is not None:
                current_snapshot = snap.model_dump()

        if current_snapshot is None:
            raise HistoryVersionError(
                f"No trade details snapshot is available for version {version}."
            )

        return TradeSnapshot.model_validate(current_snapshot)

    def get_trade_differences(self, version_a: int, version_b: int) -> dict[str, tuple]:
        """
        Compare the trade details at two different moments in history.
        `version` corresponds to the index in the history array (e.g. 0 is creation).
        """
        dict_a = self.get_details_at_version(version_a).model_dump()
        dict_b = self.get_details_at_version(version_b).model_dump()

        diffs = {}
        # Identify changed keys
        all_keys = set(dict_a.keys()).union(set(dict_b.keys()))
        for k in all_keys:
            val_a = dict_a.get(k)
            val_b = dict_b.get(k)
            if val_a != val_b:
                diffs[k] = (val_a, val_b)
        return diffs
