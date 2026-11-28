"""Unit tests for the explicit domain <-> ORM model mappers (no database).

Rules: RN-01/RN-02 (amounts stay `Decimal` with their currency), RN-04/RN-05/RN-06/RN-17
(every contract term survives the mapping), RN-05 (optional informative settlement gross
amount), RN-41 (entities are rebuilt through the domain constructors, so they are
revalidated on the way back), RN-20 (batch source, type and content hash survive the
mapping and are revalidated).
"""

from datetime import date
from decimal import Decimal

import pytest

from conciliacao.domain.batch import Batch, BatchType
from conciliacao.domain.contract import Contract
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import (
    InvalidBatchError,
    InvalidContractError,
    InvalidCurrencyError,
    InvalidFeeRateError,
    InvalidLedgerEntryError,
    InvalidSettlementError,
)
from conciliacao.domain.money import Money
from conciliacao.infrastructure.db.mappers import (
    batch_from_model,
    batch_to_model,
    contract_from_model,
    contract_to_model,
    ledger_entry_from_model,
    ledger_entry_to_model,
    settlement_from_model,
    settlement_to_model,
)
from conciliacao.infrastructure.db.models import (
    BatchModel,
    ContractModel,
    LedgerEntryModel,
    SettlementModel,
)
from tests.builders import brl, make_contract, make_ledger_entry, make_settlement


def usd(amount: str) -> Money:
    return Money(Decimal(amount), "USD")


def _contract_model(**overrides: object) -> ContractModel:
    """A model as loaded from the database: NUMERIC scale padded (9,6 and 18,2)."""
    fields: dict[str, object] = {
        "source": "ACQUIRER_A",
        "currency": "BRL",
        "fee_rate": Decimal("0.019900"),
        "fixed_fee": Decimal("0.50"),
        "amount_tolerance": Decimal("0.05"),
        "settlement_days": 2,
        "date_tolerance_days": 1,
        "valid_from": date(2026, 1, 1),
        "valid_until": date(2026, 12, 31),
    }
    fields.update(overrides)
    return ContractModel(**fields)


# ---------------------------------------------------------------- Contract


def test_rn04_rn05_rn06_rn17_contract_to_model_copies_every_term() -> None:
    # Arrange
    contract = make_contract(
        source="ACQUIRER_B",
        currency="USD",
        fee_rate=Decimal("0.0199"),
        fixed_fee=usd("0.50"),
        amount_tolerance=usd("0.05"),
        settlement_days=30,
        date_tolerance_days=3,
        valid_from=date(2026, 1, 1),
        valid_until=date(2026, 12, 31),
    )
    # Act
    model = contract_to_model(contract)
    # Assert
    assert model.id is None  # surrogate key is assigned by the database
    assert model.source == "ACQUIRER_B"
    assert model.currency == "USD"
    assert model.fee_rate == Decimal("0.0199")
    assert model.fixed_fee == Decimal("0.50")
    assert model.amount_tolerance == Decimal("0.05")
    assert model.settlement_days == 30
    assert model.date_tolerance_days == 3
    assert model.valid_from == date(2026, 1, 1)
    assert model.valid_until == date(2026, 12, 31)


def test_rn05_contract_default_tolerance_is_stored_as_zero_in_contract_currency() -> None:
    # Arrange: tolerance omitted, so the contract applies its 0.00 default (RN-05)
    contract = make_contract(currency="USD", fixed_fee=usd("0.50"))
    # Act
    model = contract_to_model(contract)
    # Assert
    assert model.amount_tolerance == Decimal("0.00")
    assert model.currency == "USD"


def test_rn06_contract_without_valid_until_is_stored_as_null() -> None:
    # Arrange
    contract = make_contract(valid_until=None)
    # Act
    model = contract_to_model(contract)
    # Assert
    assert model.valid_until is None


@pytest.mark.parametrize(
    "contract",
    [
        pytest.param(make_contract(), id="default-tolerance-and-open-validity"),
        pytest.param(
            make_contract(amount_tolerance=brl("0.05"), valid_until=date(2026, 12, 31)),
            id="explicit-tolerance-and-closed-validity",
        ),
        pytest.param(
            make_contract(
                currency="USD",
                fee_rate=Decimal("0.999999"),
                fixed_fee=usd("0.00"),
                settlement_days=0,
                date_tolerance_days=0,
            ),
            id="usd-with-limit-values",
        ),
    ],
)
def test_rn04_rn05_rn06_contract_round_trip_returns_equal_contract(contract: Contract) -> None:
    # Act
    result = contract_from_model(contract_to_model(contract))
    # Assert
    assert result == contract


def test_rn04_rn05_contract_from_model_accepts_numeric_scale_padded_by_database() -> None:
    # Arrange: NUMERIC(9,6) returns 0.019900 for a fee rate stored as 0.0199
    model = _contract_model()
    # Act
    contract = contract_from_model(model)
    # Assert
    assert contract == Contract(
        source="ACQUIRER_A",
        currency="BRL",
        fee_rate=Decimal("0.0199"),
        fixed_fee=brl("0.50"),
        settlement_days=2,
        date_tolerance_days=1,
        valid_from=date(2026, 1, 1),
        valid_until=date(2026, 12, 31),
        amount_tolerance=brl("0.05"),
    )


def test_rn02_contract_from_model_revalidates_currency() -> None:
    # Arrange
    model = _contract_model(currency="brl")
    # Act / Assert
    with pytest.raises(InvalidCurrencyError, match="brl"):
        contract_from_model(model)


def test_rn04_contract_from_model_revalidates_fee_rate() -> None:
    # Arrange
    model = _contract_model(fee_rate=Decimal("1.000000"))
    # Act / Assert
    with pytest.raises(InvalidFeeRateError, match="0 <= fee_rate < 1"):
        contract_from_model(model)


def test_rn05_contract_from_model_revalidates_amount_tolerance() -> None:
    # Arrange
    model = _contract_model(amount_tolerance=Decimal("-0.01"))
    # Act / Assert
    with pytest.raises(InvalidContractError, match="amount_tolerance must be >= 0"):
        contract_from_model(model)


# ---------------------------------------------------------------- LedgerEntry


def test_rn01_rn02_ledger_entry_to_model_copies_every_field() -> None:
    # Arrange
    entry = make_ledger_entry(
        source="ACQUIRER_B",
        transaction_id="TX-9",
        transaction_date=date(2025, 12, 31),
        gross_amount=usd("1234.56"),
    )
    # Act
    model = ledger_entry_to_model(entry)
    # Assert
    assert model.id is None
    assert model.source == "ACQUIRER_B"
    assert model.transaction_id == "TX-9"
    assert model.transaction_date == date(2025, 12, 31)
    assert model.gross_amount == Decimal("1234.56")
    assert model.currency == "USD"


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param(make_ledger_entry(), id="brl"),
        pytest.param(make_ledger_entry(gross_amount=usd("0.01")), id="usd-smallest"),
        pytest.param(
            make_ledger_entry(
                source="ACQUIRER_B", transaction_id="TX-42", transaction_date=date(2025, 12, 31)
            ),
            id="non-default-fields",
        ),
    ],
)
def test_rn01_rn02_ledger_entry_round_trip_returns_equal_entry(entry: LedgerEntry) -> None:
    # Act
    result = ledger_entry_from_model(ledger_entry_to_model(entry))
    # Assert
    assert result == entry


def test_rn41_ledger_entry_from_model_revalidates_required_fields() -> None:
    # Arrange
    model = LedgerEntryModel(
        source="ACQUIRER_A",
        transaction_id="   ",
        transaction_date=date(2026, 3, 10),
        gross_amount=Decimal("100.00"),
        currency="BRL",
    )
    # Act / Assert
    with pytest.raises(InvalidLedgerEntryError, match="transaction_id"):
        ledger_entry_from_model(model)


# ---------------------------------------------------------------- Settlement


def test_rn05_settlement_to_model_copies_every_field_with_gross_amount() -> None:
    # Arrange
    settlement = make_settlement(
        source="ACQUIRER_B",
        transaction_id="TX-9",
        settlement_id="ST-9",
        settlement_date=date(2026, 3, 12),
        net_amount=usd("97.51"),
        gross_amount=usd("100.00"),
    )
    # Act
    model = settlement_to_model(settlement)
    # Assert
    assert model.id is None
    assert model.source == "ACQUIRER_B"
    assert model.transaction_id == "TX-9"
    assert model.settlement_id == "ST-9"
    assert model.settlement_date == date(2026, 3, 12)
    assert model.net_amount == Decimal("97.51")
    assert model.gross_amount == Decimal("100.00")
    assert model.currency == "USD"


def test_rn05_settlement_without_gross_amount_is_stored_as_null() -> None:
    # Arrange
    settlement = make_settlement(gross_amount=None)
    # Act
    model = settlement_to_model(settlement)
    # Assert
    assert model.gross_amount is None
    assert model.net_amount == Decimal("97.51")
    assert model.currency == "BRL"


@pytest.mark.parametrize(
    "settlement",
    [
        pytest.param(make_settlement(), id="without-gross"),
        pytest.param(make_settlement(gross_amount=brl("100.00")), id="with-gross"),
        pytest.param(
            make_settlement(net_amount=usd("0.01"), gross_amount=usd("0.02")), id="usd-smallest"
        ),
        pytest.param(
            make_settlement(
                source="ACQUIRER_B",
                transaction_id="TX-42",
                settlement_id="ST-42",
                settlement_date=date(2025, 12, 31),
            ),
            id="non-default-fields",
        ),
    ],
)
def test_rn05_settlement_round_trip_returns_equal_settlement(settlement: Settlement) -> None:
    # Act
    result = settlement_from_model(settlement_to_model(settlement))
    # Assert
    assert result == settlement


def test_rn05_settlement_from_model_with_null_gross_has_no_gross_amount() -> None:
    # Arrange
    model = SettlementModel(
        source="ACQUIRER_A",
        transaction_id="TX-1",
        settlement_id="ST-1",
        settlement_date=date(2026, 3, 12),
        net_amount=Decimal("97.51"),
        gross_amount=None,
        currency="BRL",
    )
    # Act
    settlement = settlement_from_model(model)
    # Assert
    assert settlement == Settlement(
        source="ACQUIRER_A",
        transaction_id="TX-1",
        settlement_id="ST-1",
        settlement_date=date(2026, 3, 12),
        net_amount=brl("97.51"),
        gross_amount=None,
    )


def test_rn41_settlement_from_model_revalidates_required_fields() -> None:
    # Arrange
    model = SettlementModel(
        source="ACQUIRER_A",
        transaction_id="TX-1",
        settlement_id="",
        settlement_date=date(2026, 3, 12),
        net_amount=Decimal("97.51"),
        gross_amount=None,
        currency="BRL",
    )
    # Act / Assert
    with pytest.raises(InvalidSettlementError, match="settlement_id"):
        settlement_from_model(model)


# ---------------------------------------------------------------- Batch

_HASH = "a2a653d2e232d14c8dfe8f9957077664ea1c24c9473f816b8c7bdb0b6e1f1248"


def test_rn20_batch_to_model_copies_every_field_with_the_type_value() -> None:
    # Arrange
    batch = Batch(source="ACQUIRER_B", batch_type=BatchType.LEDGER_ENTRIES, content_hash=_HASH)
    # Act
    model = batch_to_model(batch)
    # Assert
    assert model.id is None
    assert model.source == "ACQUIRER_B"
    assert model.batch_type == "LEDGER_ENTRIES"
    assert model.content_hash == _HASH


@pytest.mark.parametrize("batch_type", list(BatchType))
def test_rn20_batch_round_trip_returns_equal_batch(batch_type: BatchType) -> None:
    # Arrange
    batch = Batch(source="ACQUIRER_A", batch_type=batch_type, content_hash=_HASH)
    # Act
    result = batch_from_model(batch_to_model(batch))
    # Assert
    assert result == batch


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        pytest.param({"batch_type": "settlements"}, "batch_type", id="unknown-type"),
        pytest.param({"content_hash": _HASH.upper()}, "content_hash", id="uppercase-hash"),
        pytest.param({"source": " "}, "source", id="blank-source"),
    ],
)
def test_rn20_batch_from_model_revalidates_every_field(
    overrides: dict[str, object], field: str
) -> None:
    # Arrange
    values: dict[str, object] = {
        "source": "ACQUIRER_A",
        "batch_type": "SETTLEMENTS",
        "content_hash": _HASH,
        **overrides,
    }
    model = BatchModel(**values)
    # Act / Assert
    with pytest.raises(InvalidBatchError, match=field):
        batch_from_model(model)
