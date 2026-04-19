import pytest
import uuid

from validus_trade.domain.models import User, Trade
from validus_trade.domain.exceptions import EntityNotFoundError
from validus_trade.adapters.in_memory_repository import InMemoryRepository


def test_missing_user_raises_specific_error():
    user_repo = InMemoryRepository[User, str](
        target_type=User, id_extractor=lambda u: u.user_id
    )
    with pytest.raises(
        EntityNotFoundError, match="User with ID 'MissingUser' not found."
    ):
        user_repo.get_or_raise("MissingUser")


def test_missing_trade_raises_specific_error():
    trade_repo = InMemoryRepository[Trade, object](
        target_type=Trade, id_extractor=lambda t: t.trade_id
    )
    dummy_uuid = uuid.uuid4()
    with pytest.raises(
        EntityNotFoundError, match=f"Trade with ID '{dummy_uuid}' not found."
    ):
        trade_repo.get_or_raise(dummy_uuid)


def test_duplicate_entity_raises_value_error_with_type_name():
    user_repo = InMemoryRepository[User, str](
        target_type=User, id_extractor=lambda u: u.user_id
    )
    user = User(user_id="U1", is_approver=False)
    user_repo.add(user)

    with pytest.raises(ValueError, match="User with ID 'U1' already exists."):
        user_repo.add(user)
