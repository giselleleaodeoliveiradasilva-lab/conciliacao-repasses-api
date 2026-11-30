"""Unit tests for the mappers of stored results and audit events (no database).

Rules: RN-12 (discrepancies in the fixed order, stored as one text), RN-30 (every field of a
stored result survives the mapping), RN-31/RN-33 (every field of an event survives, hashes
included), RN-40 (the instant comes back in UTC whatever the offset the driver used).
Rows are rebuilt through the domain constructors, so invalid stored values raise the domain
error instead of producing an invalid object.
"""

from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

import pytest

from conciliacao.domain.audit import AuditEventType
from conciliacao.domain.errors import InvalidAuditEventError, InvalidReconciliationResultError
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus
from conciliacao.infrastructure.db.mappers import (
    audit_event_from_model,
    audit_event_to_model,
    stored_result_from_model,
    stored_result_to_model,
)
from tests.builders import make_audit_event, make_stored_result


@pytest.mark.parametrize(
    ("discrepancies", "stored"),
    [
        pytest.param((), "", id="none"),
        pytest.param((DiscrepancyType.DUPLICIDADE,), "DUPLICIDADE", id="one"),
        pytest.param(
            tuple(DiscrepancyType),
            "VALOR,PRAZO,MOEDA,ORFAO_INTERNO,ORFAO_EXTERNO,DUPLICIDADE",
            id="all",
        ),
    ],
)
def test_rn12_rn30_stored_result_round_trip_keeps_every_field(
    discrepancies: tuple[DiscrepancyType, ...], stored: str
) -> None:
    # Arrange
    result = make_stored_result(
        discrepancies=discrepancies, previous_result_id=UUID(int=9, version=4)
    )
    # Act
    model = stored_result_to_model(result)
    # Assert
    assert model.discrepancies == stored
    assert (model.source, model.transaction_id, model.status) == (
        "ACQUIRER_A",
        "TX-1",
        "DIVERGENTE",
    )
    assert (model.result_id, model.previous_result_id) == (
        result.result_id,
        UUID(int=9, version=4),
    )
    assert stored_result_from_model(model) == result


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("status", "FINALIZADO", "status must be a ReconciliationStatus value"),
        ("discrepancies", "VALOR,OUTRA", "discrepancies must be a DiscrepancyType value"),
        ("discrepancies", "PRAZO,VALOR", "declaration order"),
        ("source", " ", "key.source"),
    ],
)
def test_rn30_stored_result_from_model_revalidates_the_row(
    field: str, value: str, message: str
) -> None:
    # Arrange
    model = stored_result_to_model(make_stored_result())
    setattr(model, field, value)
    # Act / Assert
    with pytest.raises(InvalidReconciliationResultError, match=message):
        stored_result_from_model(model)


@pytest.mark.parametrize(
    "previous_state",
    [pytest.param(None, id="no-previous-state"), pytest.param(ReconciliationStatus.PENDENTE)],
)
def test_rn31_rn33_audit_event_round_trip_keeps_every_field(
    previous_state: ReconciliationStatus | None,
) -> None:
    # Arrange
    event = make_audit_event(
        event_type=AuditEventType.RESOLUCAO,
        previous_state=previous_state,
        reason="motivo da resolução",
        author="analista",
        previous_hash="cd" * 32,
    )
    # Act
    model = audit_event_to_model(event)
    # Assert
    assert (model.event_type, model.entity_type, model.new_state) == (
        "RESOLUCAO",
        "RESULTADO_CONCILIACAO",
        "CONCILIADO",
    )
    assert model.previous_state == (None if previous_state is None else "PENDENTE")
    assert (model.previous_hash, model.hash) == ("cd" * 32, "ab" * 32)
    assert audit_event_from_model(model) == event


def test_rn40_instant_read_in_another_offset_comes_back_in_utc() -> None:
    # Arrange: what psycopg returns for a session in America/Sao_Paulo
    model = audit_event_to_model(make_audit_event())
    model.occurred_at = datetime(
        2026, 11, 30, 9, 34, 56, 123456, tzinfo=timezone(timedelta(hours=-3))
    )
    # Act
    event = audit_event_from_model(model)
    # Assert
    assert event.occurred_at == datetime(2026, 11, 30, 12, 34, 56, 123456, tzinfo=UTC)
    assert event.occurred_at.tzinfo is UTC


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("event_type", "AJUSTE_MANUAL", "event_type must be a AuditEventType value"),
        ("entity_type", "LOTE", "entity_type must be a AuditEntityType value"),
        ("previous_state", "pendente", "previous_state must be a ReconciliationStatus value"),
        ("new_state", "OUTRO", "new_state must be a ReconciliationStatus value"),
        ("hash", "AB" * 32, "hash must be 64 lowercase"),
        ("author", " ", "author"),
    ],
)
def test_rn31_audit_event_from_model_revalidates_the_row(
    field: str, value: str, message: str
) -> None:
    # Arrange
    model = audit_event_to_model(make_audit_event())
    setattr(model, field, value)
    # Act / Assert
    with pytest.raises(InvalidAuditEventError, match=message):
        audit_event_from_model(model)
