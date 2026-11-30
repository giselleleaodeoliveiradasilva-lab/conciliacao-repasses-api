"""Unit tests for the audit event of the domain (RN-31, RN-33, RN-40).

The event and its validations are pure Python: no clock, no hash computation (the hash is
computed by the application, RN-33). The domain only checks the shape of every field.
"""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import pytest

from conciliacao.domain.audit import (
    GENESIS_HASH,
    SYSTEM_AUTHOR,
    AuditEntityType,
    AuditEvent,
    AuditEventType,
)
from conciliacao.domain.errors import DomainError, InvalidAuditEventError
from conciliacao.domain.reconciliation import ReconciliationStatus
from tests.builders import make_audit_event

_HASH = "ab" * 32


def _field(name: str, value: object) -> dict[str, Any]:
    """Keyword arguments overriding one field with a value of any type (invalid on purpose)."""
    return {name: value}


def test_rn31_event_types_and_entity_keep_their_portuguese_values() -> None:
    # Act / Assert
    assert [member.value for member in AuditEventType] == [
        "TRANSICAO_AUTOMATICA",
        "AJUSTE",
        "RESOLUCAO",
        "ESTORNO",
    ]
    assert [member.value for member in AuditEntityType] == ["RESULTADO_CONCILIACAO"]


@pytest.mark.parametrize(
    ("event_type", "manual"),
    [
        (AuditEventType.TRANSICAO_AUTOMATICA, False),
        (AuditEventType.AJUSTE, True),
        (AuditEventType.RESOLUCAO, True),
        (AuditEventType.ESTORNO, True),
    ],
)
def test_rn30_rn31_only_the_automatic_transition_is_not_manual(
    event_type: AuditEventType, manual: bool
) -> None:
    # Act / Assert
    assert event_type.is_manual is manual


def test_rn31_engine_author_and_genesis_hash_constants() -> None:
    # Assert
    assert SYSTEM_AUTHOR == "sistema"
    assert GENESIS_HASH == "0" * 64


def test_rn31_event_keeps_every_field() -> None:
    # Arrange
    instant = datetime(2026, 11, 30, 12, 34, 56, 123456, tzinfo=UTC)
    # Act
    event = AuditEvent(
        event_id=UUID(int=1),
        event_type=AuditEventType.AJUSTE,
        entity_type=AuditEntityType.RESULTADO_CONCILIACAO,
        entity_id=UUID(int=2),
        previous_state=ReconciliationStatus.DIVERGENTE,
        new_state=ReconciliationStatus.CONCILIADO,
        reason="valor confirmado com a origem",
        author="analista@empresa",
        occurred_at=instant,
        correlation_id=UUID(int=3),
        previous_hash=GENESIS_HASH,
        hash=_HASH,
    )
    # Assert
    assert (event.event_id, event.entity_id, event.correlation_id) == (
        UUID(int=1),
        UUID(int=2),
        UUID(int=3),
    )
    assert event.previous_state is ReconciliationStatus.DIVERGENTE
    assert event.new_state is ReconciliationStatus.CONCILIADO
    assert event.reason == "valor confirmado com a origem"
    assert event.occurred_at == instant
    assert (event.previous_hash, event.hash) == (GENESIS_HASH, _HASH)


def test_rn30_event_is_immutable() -> None:
    # Arrange
    event = make_audit_event()
    # Act / Assert
    with pytest.raises(FrozenInstanceError):
        event.reason = "changed"  # type: ignore[misc]


def test_rn31_automatic_transition_may_have_no_previous_state_nor_reason() -> None:
    # Act
    event = make_audit_event(
        event_type=AuditEventType.TRANSICAO_AUTOMATICA, previous_state=None, reason=None
    )
    # Assert
    assert event.previous_state is None
    assert event.reason is None


@pytest.mark.parametrize(
    "event_type", [AuditEventType.AJUSTE, AuditEventType.RESOLUCAO, AuditEventType.ESTORNO]
)
@pytest.mark.parametrize("reason", [None, "", "   ", "\t\n", "\u00a0"])
def test_rn30_rn31_manual_event_requires_a_non_blank_reason(
    event_type: AuditEventType, reason: str | None
) -> None:
    # Act / Assert
    with pytest.raises(InvalidAuditEventError, match="reason"):
        make_audit_event(event_type=event_type, reason=reason)


@pytest.mark.parametrize("reason", ["", "  ", "\n"])
def test_rn31_automatic_event_rejects_a_blank_reason(reason: str) -> None:
    # Act / Assert: absent is None; an empty text is not a reason
    with pytest.raises(InvalidAuditEventError, match="reason"):
        make_audit_event(event_type=AuditEventType.TRANSICAO_AUTOMATICA, reason=reason)


@pytest.mark.parametrize("author", ["", "   ", "\u00a0", None, 1])
def test_rn31_author_must_be_a_non_blank_str(author: object) -> None:
    # Act / Assert
    with pytest.raises(InvalidAuditEventError, match="author"):
        make_audit_event(author=author)  # type: ignore[arg-type]


@pytest.mark.parametrize("field", ["reason", "author"])
@pytest.mark.parametrize("text", ["a\x00b", "a\ud800b"])
def test_rn31_rn33_text_must_be_storable_and_encodable_in_utf8(field: str, text: str) -> None:
    # Act / Assert: NUL cannot be stored in PostgreSQL text; a lone surrogate has no UTF-8
    with pytest.raises(InvalidAuditEventError, match=field):
        make_audit_event(**_field(field, text))


def test_rn31_reason_with_any_unicode_text_is_kept_as_is() -> None:
    # Act
    event = make_audit_event(reason='  ação "manual" \\ \n€ 🙂  ')
    # Assert: no trimming nor normalization
    assert event.reason == '  ação "manual" \\ \n€ 🙂  '


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("event_id", "00000000-0000-0000-0000-000000000001"),
        ("entity_id", 1),
        ("correlation_id", None),
        ("event_type", "AJUSTE"),
        ("entity_type", "RESULTADO_CONCILIACAO"),
        ("previous_state", "PENDENTE"),
        ("new_state", None),
        ("new_state", "CONCILIADO"),
    ],
)
def test_rn31_field_of_the_wrong_type_is_rejected(field: str, value: object) -> None:
    # Act / Assert
    with pytest.raises(InvalidAuditEventError, match=field):
        make_audit_event(**_field(field, value))


@pytest.mark.parametrize(
    "instant",
    [
        pytest.param(datetime(2026, 11, 30, 12, 0), id="naive"),  # noqa: DTZ001
        pytest.param(date(2026, 11, 30), id="date"),
        pytest.param("2026-11-30T12:00:00Z", id="str"),
        pytest.param(None, id="none"),
    ],
)
def test_rn40_naive_or_non_datetime_instant_is_rejected(instant: object) -> None:
    # Act / Assert
    with pytest.raises(InvalidAuditEventError, match="occurred_at"):
        make_audit_event(occurred_at=instant)  # type: ignore[arg-type]


def test_rn40_instant_in_another_offset_is_stored_in_utc() -> None:
    # Arrange: 09:34:56 at -03:00 is 12:34:56 UTC
    brasilia = timezone(timedelta(hours=-3))
    # Act
    event = make_audit_event(occurred_at=datetime(2026, 11, 30, 9, 34, 56, 1, tzinfo=brasilia))
    # Assert
    assert event.occurred_at == datetime(2026, 11, 30, 12, 34, 56, 1, tzinfo=UTC)
    assert event.occurred_at.tzinfo is UTC


@pytest.mark.parametrize("field", ["previous_hash", "hash"])
@pytest.mark.parametrize(
    "value",
    [
        pytest.param("AB" * 32, id="uppercase"),
        pytest.param("ab" * 31, id="62-chars"),
        pytest.param("ab" * 32 + "a", id="65-chars"),
        pytest.param("g" * 64, id="not-hex"),
        pytest.param("", id="empty"),
        pytest.param(None, id="none"),
        pytest.param(b"ab" * 32, id="bytes"),
    ],
)
def test_rn33_hashes_must_be_64_lowercase_hex_chars(field: str, value: object) -> None:
    # Act / Assert
    with pytest.raises(InvalidAuditEventError, match=field):
        make_audit_event(**_field(field, value))


def test_rn42_invalid_audit_event_error_is_a_domain_error() -> None:
    # Assert
    assert issubclass(InvalidAuditEventError, DomainError)


def test_rn31_equal_events_built_separately_are_equal() -> None:
    # Arrange
    fields: dict[str, Any] = {"reason": "motivo", "event_type": AuditEventType.ESTORNO}
    # Act / Assert
    assert make_audit_event(**fields) == make_audit_event(**fields)
    assert replace(make_audit_event(**fields), reason="outro") != make_audit_event(**fields)


@pytest.mark.parametrize(
    "instant",
    [
        pytest.param(datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=1))), id="before-year-1"),
        pytest.param(
            datetime(9999, 12, 31, 23, 59, tzinfo=timezone(timedelta(hours=-1))),
            id="after-year-9999",
        ),
    ],
)
def test_rn40_instant_outside_the_utc_range_is_rejected(instant: datetime) -> None:
    # Act / Assert: the same instant in UTC does not fit in `datetime`
    with pytest.raises(InvalidAuditEventError, match="occurred_at"):
        make_audit_event(occurred_at=instant)
