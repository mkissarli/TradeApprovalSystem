from decimal import Decimal
from datetime import date
from enum import Enum
from typing import Set, Any, Optional
import uuid

from pydantic import BaseModel, Field, model_validator

from validus_trade.domain.exceptions import TradeValidationError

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
    SPOT = "Spot"
    OPTION = "Option"
    SWAP = "Swap"

class TradeDirection(str, Enum):
    BUY = "Buy"
    SELL = "Sell"

class User(BaseModel):
    user_id: str
    is_approver: bool = False

    model_config = {
        "frozen": True
    }

class TradeDetails(BaseModel):
    trading_entity: str
    counterparty: str
    direction: TradeDirection
    style: TradeStyle = TradeStyle.FORWARD  # Explicitly Forward contract as per requirements
    notional_currency: str
    notional_amount: Decimal = Field(gt=0, description="Size of the trade")
    underlying: Set[str]
    trade_date: date
    value_date: date
    delivery_date: date
    strike: Optional[Decimal] = None  # Only available after trades are executed

    model_config = {
        "frozen": True,
        "use_enum_values": True,
    }

    @model_validator(mode="after")
    def validate_rules(self) -> "TradeDetails":
        # Rule 1: Trade Date <= Value Date <= Delivery Date
        if not (self.trade_date <= self.value_date <= self.delivery_date):
            raise TradeValidationError("Dates must follow: Trade Date <= Value Date <= Delivery Date")
        
        # Rule 2: Notional currency must be part of the underlying
        if self.notional_currency not in self.underlying:
            raise TradeValidationError("Notional Currency must be part of the Underlying currencies")
            
        # Optional: Strike presence check could go here if we enforced it based on state,
        # but since TradeDetails is stateless, the workflow manages when Strike is expected.
        return self

class AuditRecord(BaseModel):
    action: TradeAction
    user_id: str
    timestamp: float
    previous_state: TradeState
    new_state: TradeState
    details_snapshot: Optional[TradeDetails] = None  # If there was a mutation to details
    
    model_config = {
        "frozen": True,
        "use_enum_values": True,
    }

class Trade(BaseModel):
    trade_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    requester_id: str
    details: TradeDetails
    state: TradeState = TradeState.DRAFT
    
    # Note on Storage: In a NoSQL (MongoDB) context, this list seamlessly maps as an 
    # embedded array mapping. In a Relational database (MySQL/SQLAlchemy) context, 
    # this maps to a one-to-many relationship referencing a child `trade_audit` table.
    history: list[AuditRecord] = Field(default_factory=list)

    def get_tabular_history(self) -> list[dict[str, Any]]:
        """Returns a list of dicts suitable for tabular display."""
        history_list = []
        for record in self.history:
            history_list.append({
                "action": record.action,
                "user_id": record.user_id,
                "timestamp": record.timestamp,
                "previous_state": record.previous_state,
                "new_state": record.new_state,
            })
        return history_list

    def _get_details_at_version(self, target_v: int) -> dict:
        if not self.history:
            return self.details.model_dump()
            
        current = {}
        for i in range(min(target_v + 1, len(self.history))):
            snap = self.history[i].details_snapshot
            if snap is not None:
                current = snap.model_dump()
        return current

    def get_trade_differences(self, version_a: int, version_b: int) -> dict[str, tuple]:
        """
        Compare the trade details at two different moments in history.
        `version` corresponds to the index in the history array (e.g. 0 is creation).
        """
        dict_a = self._get_details_at_version(version_a)
        dict_b = self._get_details_at_version(version_b)

        diffs = {}
        # Identify changed keys
        all_keys = set(dict_a.keys()).union(set(dict_b.keys()))
        for k in all_keys:
            val_a = dict_a.get(k)
            val_b = dict_b.get(k)
            if val_a != val_b:
                diffs[k] = (val_a, val_b)
        return diffs
