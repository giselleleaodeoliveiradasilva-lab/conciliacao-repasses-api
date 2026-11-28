"""Tests for the `LedgerEntry` and `Settlement` entities.

Rules: RN-40 (business dates are plain `date`), RN-41 (required fields not empty),
RN-05 (settlement gross amount is informative only), RN-01/RN-02 (amounts are `Money`).
"""

import dataclasses
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import (
    CurrencyMismatchError,
    DomainError,
    InvalidLedgerEntryError,
    InvalidSettlementError,
)
from conciliacao.domain.money import Money
from tests.builders import brl, make_ledger_entry, make_settlement

_BLANK_OR_NON_STR = [
    pytest.param("", id="empty"),
    pytest.param("   ", id="spaces-only"),
    pytest.param("\t\n", id="whitespace-only"),
    pytest.param(None, id="none"),
    pytest.param(1, id="int"),
]

_NOT_PLAIN_DATE = [
    pytest.param(datetime(2026, 3, 10, tzinfo=UTC), id="aware-datetime"),
    pytest.param(datetime(2026, 3, 10), id="naive-datetime"),  # noqa: DTZ001
    pytest.param("2026-03-10", id="str"),
    pytest.param(None, id="none"),
]

_NOT_MONEY = [
    pytest.param(Decimal("100.00"), id="decimal"),
    pytest.param("100.00", id="str"),
    pytest.param(100, id="int"),
    pytest.param(None, id="none"),
]

# ================================================================ LedgerEntry


def test_rn10_ledger_entry_keeps_its_fields() -> None:
    # Act
    entry = LedgerEntry(
        source="ACQUIRER_A",
        transaction_id="TX-1",
        transaction_date=date(2026, 3, 10),
        gross_amount=brl("100.00"),
    )
    # Assert
    assert entry.source == "ACQUIRER_A"
    assert entry.transaction_id == "TX-1"
    assert entry.transaction_date == date(2026, 3, 10)
    assert entry.gross_amount == brl("100.00")


@pytest.mark.parametrize("field", ["source", "transaction_id"])
@pytest.mark.parametrize("value", _BLANK_OR_NON_STR)
def test_rn41_ledger_entry_rejects_empty_or_non_str_required_field(field: str, value: Any) -> None:
    with pytest.raises(InvalidLedgerEntryError, match=f"{field} must be a non-empty str"):
        make_ledger_entry(**{field: value})


@pytest.mark.parametrize("value", _NOT_PLAIN_DATE)
def test_rn40_ledger_entry_rejects_transaction_date_that_is_not_plain_date(value: Any) -> None:
    with pytest.raises(InvalidLedgerEntryError, match="transaction_date must be a date"):
        make_ledger_entry(transaction_date=value)


@pytest.mark.parametrize("value", _NOT_MONEY)
def test_rn01_rn02_ledger_entry_rejects_gross_amount_that_is_not_money(value: Any) -> None:
    with pytest.raises(InvalidLedgerEntryError, match="gross_amount must be Money"):
        LedgerEntry(
            source="ACQUIRER_A",
            transaction_id="TX-1",
            transaction_date=date(2026, 3, 10),
            gross_amount=value,
        )


@pytest.mark.parametrize(
    "amount",
    [pytest.param("0.00", id="zero"), pytest.param("-10.00", id="negative")],
)
def test_rn41_ledger_entry_leaves_positive_amount_check_to_the_boundary(amount: str) -> None:
    # RN-41: "> 0" is validated at the input boundary, not in the domain entities.
    entry = make_ledger_entry(gross_amount=brl(amount))
    assert entry.gross_amount == brl(amount)


def test_rn30_ledger_entry_is_immutable() -> None:
    entry = make_ledger_entry()
    with pytest.raises(dataclasses.FrozenInstanceError):
        entry.transaction_id = "TX-2"  # type: ignore[misc]


# ================================================================ Settlement


def test_rn10_settlement_keeps_its_fields_and_has_no_gross_amount_by_default() -> None:
    # Act
    settlement = Settlement(
        source="ACQUIRER_A",
        transaction_id="TX-1",
        settlement_id="ST-1",
        settlement_date=date(2026, 3, 12),
        net_amount=brl("97.51"),
    )
    # Assert
    assert settlement.source == "ACQUIRER_A"
    assert settlement.transaction_id == "TX-1"
    assert settlement.settlement_id == "ST-1"
    assert settlement.settlement_date == date(2026, 3, 12)
    assert settlement.net_amount == brl("97.51")
    assert settlement.gross_amount is None


def test_rn05_settlement_keeps_informative_gross_amount() -> None:
    settlement = make_settlement(gross_amount=brl("100.00"))
    assert settlement.gross_amount == brl("100.00")


@pytest.mark.parametrize("field", ["source", "transaction_id", "settlement_id"])
@pytest.mark.parametrize("value", _BLANK_OR_NON_STR)
def test_rn41_settlement_rejects_empty_or_non_str_required_field(field: str, value: Any) -> None:
    with pytest.raises(InvalidSettlementError, match=f"{field} must be a non-empty str"):
        make_settlement(**{field: value})


@pytest.mark.parametrize("value", _NOT_PLAIN_DATE)
def test_rn40_settlement_rejects_settlement_date_that_is_not_plain_date(value: Any) -> None:
    with pytest.raises(InvalidSettlementError, match="settlement_date must be a date"):
        make_settlement(settlement_date=value)


@pytest.mark.parametrize("value", _NOT_MONEY)
def test_rn01_rn02_settlement_rejects_net_amount_that_is_not_money(value: Any) -> None:
    with pytest.raises(InvalidSettlementError, match="net_amount must be Money"):
        Settlement(
            source="ACQUIRER_A",
            transaction_id="TX-1",
            settlement_id="ST-1",
            settlement_date=date(2026, 3, 12),
            net_amount=value,
        )


def test_rn02_rn05_settlement_rejects_gross_amount_in_other_currency() -> None:
    with pytest.raises(CurrencyMismatchError, match="gross_amount currency USD"):
        make_settlement(net_amount=brl("97.51"), gross_amount=Money(Decimal("100.00"), "USD"))


def test_rn02_rn05_settlement_accepts_gross_amount_in_net_amount_currency() -> None:
    # Arrange / Act
    settlement = make_settlement(
        net_amount=Money(Decimal("97.51"), "USD"), gross_amount=Money(Decimal("100.00"), "USD")
    )
    # Assert
    assert settlement.gross_amount == Money(Decimal("100.00"), "USD")


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(Decimal("100.00"), id="decimal"),
        pytest.param("100.00", id="str"),
        pytest.param(100, id="int"),
    ],
)
def test_rn05_settlement_rejects_gross_amount_that_is_neither_money_nor_none(value: Any) -> None:
    with pytest.raises(InvalidSettlementError, match="gross_amount must be Money or None"):
        make_settlement(gross_amount=value)


@pytest.mark.parametrize(
    "amount",
    [pytest.param("0.00", id="zero"), pytest.param("-10.00", id="negative")],
)
def test_rn41_settlement_leaves_positive_amount_check_to_the_boundary(amount: str) -> None:
    # RN-41: "> 0" is validated at the input boundary, not in the domain entities.
    settlement = make_settlement(net_amount=brl(amount), gross_amount=brl(amount))
    assert settlement.net_amount == brl(amount)
    assert settlement.gross_amount == brl(amount)


def test_rn30_settlement_is_immutable() -> None:
    settlement = make_settlement()
    with pytest.raises(dataclasses.FrozenInstanceError):
        settlement.settlement_id = "ST-2"  # type: ignore[misc]


# ================================================================ RN-42 — error hierarchy


@pytest.mark.parametrize("error_type", [InvalidLedgerEntryError, InvalidSettlementError])
def test_rn42_entity_errors_are_domain_errors(error_type: type[Exception]) -> None:
    assert issubclass(error_type, DomainError)
