"""Domain -> database -> domain round trip through the explicit mappers.

Rules: RN-01/RN-02 (exact `Decimal` and currency), RN-04/RN-05/RN-06/RN-17 (contract terms),
RN-05 (optional settlement gross amount), RN-41 (NUMERIC(18,2) limit never truncated).
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import DataError
from sqlalchemy.orm import Session

from conciliacao.domain.contract import Contract
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.money import Money
from conciliacao.infrastructure.db.mappers import (
    contract_from_model,
    contract_to_model,
    ledger_entry_from_model,
    ledger_entry_to_model,
    settlement_from_model,
    settlement_to_model,
)
from conciliacao.infrastructure.db.models import Base
from tests.builders import brl, make_contract, make_ledger_entry, make_settlement

pytestmark = pytest.mark.integration


def _reload[T: Base](session: Session, model: T) -> T:
    """Flush `model` and load it again from the database, bypassing the identity map."""
    session.add(model)
    session.flush()
    session.expunge_all()
    return session.scalars(select(type(model))).one()


@pytest.mark.parametrize(
    "contract",
    [
        pytest.param(make_contract(), id="default-tolerance-open-validity"),
        pytest.param(
            make_contract(
                fee_rate=Decimal("0.999999"),
                fixed_fee=brl("0.00"),
                amount_tolerance=brl("0.05"),
                settlement_days=0,
                date_tolerance_days=0,
                valid_until=date(2026, 12, 31),
            ),
            id="limit-values-closed-validity",
        ),
    ],
)
def test_rn04_rn05_rn06_rn17_contract_round_trip_is_unchanged(
    session: Session, contract: Contract
) -> None:
    # Act
    loaded = contract_from_model(_reload(session, contract_to_model(contract)))
    # Assert
    assert loaded == contract


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param(make_ledger_entry(), id="brl"),
        pytest.param(
            make_ledger_entry(gross_amount=Money(Decimal("9999999999999999.99"), "USD")),
            id="largest-numeric-18-2",
        ),
    ],
)
def test_rn01_rn02_rn41_ledger_entry_round_trip_is_unchanged(
    session: Session, entry: LedgerEntry
) -> None:
    # Act
    loaded = ledger_entry_from_model(_reload(session, ledger_entry_to_model(entry)))
    # Assert
    assert loaded == entry


@pytest.mark.parametrize(
    "settlement",
    [
        pytest.param(make_settlement(), id="without-gross"),
        pytest.param(make_settlement(gross_amount=brl("100.00")), id="with-gross"),
    ],
)
def test_rn05_settlement_round_trip_is_unchanged(session: Session, settlement: Settlement) -> None:
    # Act
    loaded = settlement_from_model(_reload(session, settlement_to_model(settlement)))
    # Assert
    assert loaded == settlement


def test_rn41_money_above_numeric_18_2_is_rejected_by_the_database(session: Session) -> None:
    # Arrange: valid in the domain (Money has no magnitude ceiling, RN-01)
    entry = make_ledger_entry(gross_amount=brl("10000000000000000.00"))
    session.add(ledger_entry_to_model(entry))
    # Act / Assert
    with pytest.raises(DataError, match="numeric field overflow"):
        session.flush()
