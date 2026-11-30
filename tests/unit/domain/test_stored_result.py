"""Unit tests for the persisted reconciliation result (RN-12, RN-16, RN-30, RN-40).

A stored result is one immutable row of the history of a match key: it never changes; a new
result points to the previous one of the same key (``None`` for the first).
"""

from dataclasses import FrozenInstanceError
from datetime import date, datetime
from typing import Any
from uuid import UUID

import pytest

from conciliacao.domain.errors import (
    DomainError,
    InvalidReconciliationResultError,
    StaleReconciliationResultError,
)
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus
from conciliacao.domain.stored_result import StoredReconciliationResult
from tests.builders import make_stored_result


def _field(name: str, value: object) -> dict[str, Any]:
    """Keyword arguments overriding one field with a value of any type (invalid on purpose)."""
    return {name: value}


def test_rn30_stored_result_keeps_every_field() -> None:
    # Act
    result = StoredReconciliationResult(
        result_id=UUID(int=10),
        key=MatchKey("ACQUIRER_A", "TX-1"),
        status=ReconciliationStatus.DIVERGENTE,
        discrepancies=(DiscrepancyType.VALOR, DiscrepancyType.PRAZO),
        reference_date=date(2026, 3, 20),
        previous_result_id=UUID(int=9),
    )
    # Assert
    assert result.result_id == UUID(int=10)
    assert result.key == MatchKey("ACQUIRER_A", "TX-1")
    assert result.status is ReconciliationStatus.DIVERGENTE
    assert result.discrepancies == (DiscrepancyType.VALOR, DiscrepancyType.PRAZO)
    assert result.reference_date == date(2026, 3, 20)
    assert result.previous_result_id == UUID(int=9)


def test_rn30_first_result_of_a_key_has_no_previous() -> None:
    # Act
    result = make_stored_result(previous_result_id=None)
    # Assert
    assert result.previous_result_id is None


def test_rn30_stored_result_is_immutable() -> None:
    # Arrange
    result = make_stored_result()
    # Act / Assert
    with pytest.raises(FrozenInstanceError):
        result.status = ReconciliationStatus.CONCILIADO  # type: ignore[misc]


@pytest.mark.parametrize(
    "discrepancies",
    [
        pytest.param((), id="none"),
        pytest.param((DiscrepancyType.DUPLICIDADE,), id="one"),
        pytest.param(tuple(DiscrepancyType), id="all-in-declaration-order"),
        pytest.param((DiscrepancyType.PRAZO, DiscrepancyType.MOEDA), id="subset-in-order"),
    ],
)
def test_rn12_discrepancies_in_the_fixed_order_are_accepted(
    discrepancies: tuple[DiscrepancyType, ...],
) -> None:
    # Act
    result = make_stored_result(discrepancies=discrepancies)
    # Assert
    assert result.discrepancies == discrepancies


@pytest.mark.parametrize(
    "discrepancies",
    [
        pytest.param((DiscrepancyType.PRAZO, DiscrepancyType.VALOR), id="out-of-order"),
        pytest.param((DiscrepancyType.VALOR, DiscrepancyType.VALOR), id="repeated"),
        pytest.param([DiscrepancyType.VALOR], id="list"),
        pytest.param(("VALOR",), id="str-member"),
        pytest.param(None, id="none"),
    ],
)
def test_rn12_rn16_discrepancies_out_of_the_fixed_order_or_type_are_rejected(
    discrepancies: object,
) -> None:
    # Act / Assert
    with pytest.raises(InvalidReconciliationResultError, match="discrepancies"):
        make_stored_result(discrepancies=discrepancies)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("result_id", "00000000-0000-0000-0000-00000000000a"),
        ("result_id", None),
        ("previous_result_id", 9),
        ("status", "CONCILIADO"),
        ("key", ("ACQUIRER_A", "TX-1")),
        ("reference_date", datetime(2026, 3, 20, 0, 0)),  # noqa: DTZ001
        ("reference_date", "2026-03-20"),
    ],
)
def test_rn30_rn40_field_of_the_wrong_type_is_rejected(field: str, value: object) -> None:
    # Act / Assert
    with pytest.raises(InvalidReconciliationResultError, match=field):
        make_stored_result(**_field(field, value))


@pytest.mark.parametrize(
    "key",
    [
        pytest.param(MatchKey("", "TX-1"), id="empty-source"),
        pytest.param(MatchKey("ACQUIRER_A", "  "), id="blank-transaction-id"),
    ],
)
def test_rn10_rn41_key_parts_must_not_be_blank(key: MatchKey) -> None:
    # Act / Assert
    with pytest.raises(InvalidReconciliationResultError):
        make_stored_result(key=key)


def test_rn30_result_cannot_point_to_itself() -> None:
    # Act / Assert
    with pytest.raises(InvalidReconciliationResultError, match="previous_result_id"):
        make_stored_result(result_id=UUID(int=5), previous_result_id=UUID(int=5))


def test_rn42_result_errors_are_domain_errors() -> None:
    # Assert
    assert issubclass(InvalidReconciliationResultError, DomainError)
    assert issubclass(StaleReconciliationResultError, DomainError)
