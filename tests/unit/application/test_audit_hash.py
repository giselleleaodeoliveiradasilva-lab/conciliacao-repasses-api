"""Canonical JSON and chained hash of audit events, computed by the application (RN-33).

Fixed vectors: a known event, its canonical JSON written as a literal and the hash computed
independently of the implementation (``printf '%s%s' "$previous_hash" "$json" | sha256sum``,
also recomputed here with `hashlib` over the literal). Properties (hypothesis): the hash is
deterministic and changes with every field except the hash itself.
"""

import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from conciliacao.application.audit import audit_event_hash, canonical_json
from conciliacao.domain.audit import (
    GENESIS_HASH,
    SYSTEM_AUTHOR,
    AuditEntityType,
    AuditEvent,
    AuditEventType,
)
from conciliacao.domain.errors import InvalidAuditEventError
from conciliacao.domain.reconciliation import ReconciliationStatus
from tests.builders import make_audit_event

_CORRELATION_ID = UUID("9b2f6c1e-4d3a-4f8b-9c7d-1e2f3a4b5c6d")
_ENTITY_ID = UUID("5e6f7a8b-9c0d-4e1f-8a2b-3c4d5e6f7a8b")

_FIRST = make_audit_event(
    event_id=UUID("1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"),
    event_type=AuditEventType.TRANSICAO_AUTOMATICA,
    entity_id=_ENTITY_ID,
    previous_state=None,
    new_state=ReconciliationStatus.CONCILIADO,
    reason=None,
    author=SYSTEM_AUTHOR,
    occurred_at=datetime(2026, 11, 30, 12, 34, 56, 123456, tzinfo=UTC),
    correlation_id=_CORRELATION_ID,
    previous_hash=GENESIS_HASH,
)
_FIRST_JSON = (
    '{"author":"sistema",'
    '"correlation_id":"9b2f6c1e-4d3a-4f8b-9c7d-1e2f3a4b5c6d",'
    '"entity_id":"5e6f7a8b-9c0d-4e1f-8a2b-3c4d5e6f7a8b",'
    '"entity_type":"RESULTADO_CONCILIACAO",'
    '"event_id":"1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d",'
    '"event_type":"TRANSICAO_AUTOMATICA",'
    '"new_state":"CONCILIADO",'
    '"occurred_at":"2026-11-30T12:34:56.123456Z",'
    '"previous_hash":"0000000000000000000000000000000000000000000000000000000000000000",'
    '"previous_state":null,'
    '"reason":null}'
)
# printf '%s%s' "$(printf '0%.0s' {1..64})" "$_FIRST_JSON" | sha256sum
_FIRST_HASH = "f8ee3d3dc5a6d012c2bd80646a8f4a55849df6ae86bf8aabd74b71b59057082f"

_SECOND = make_audit_event(
    event_id=UUID("7c8d9e0f-1a2b-4c3d-9e4f-5a6b7c8d9e0f"),
    event_type=AuditEventType.AJUSTE,
    entity_id=_ENTITY_ID,
    previous_state=ReconciliationStatus.DIVERGENTE,
    new_state=ReconciliationStatus.CONCILIADO,
    reason='tarifa "extra" após conferência',
    author="analista.financeiro",
    # Written at -03:00: the canonical JSON carries the same instant in UTC.
    occurred_at=datetime(2026, 11, 30, 21, 0, 0, 1, tzinfo=timezone(timedelta(hours=-3))),
    correlation_id=_CORRELATION_ID,
    previous_hash=_FIRST_HASH,
)
_SECOND_JSON = (
    '{"author":"analista.financeiro",'
    '"correlation_id":"9b2f6c1e-4d3a-4f8b-9c7d-1e2f3a4b5c6d",'
    '"entity_id":"5e6f7a8b-9c0d-4e1f-8a2b-3c4d5e6f7a8b",'
    '"entity_type":"RESULTADO_CONCILIACAO",'
    '"event_id":"7c8d9e0f-1a2b-4c3d-9e4f-5a6b7c8d9e0f",'
    '"event_type":"AJUSTE",'
    '"new_state":"CONCILIADO",'
    '"occurred_at":"2026-12-01T00:00:00.000001Z",'
    '"previous_hash":"f8ee3d3dc5a6d012c2bd80646a8f4a55849df6ae86bf8aabd74b71b59057082f",'
    '"previous_state":"DIVERGENTE",'
    '"reason":"tarifa \\"extra\\" após conferência"}'
)
# printf '%s%s' "$_FIRST_HASH" "$_SECOND_JSON" | sha256sum   (JSON bytes in UTF-8)
_SECOND_HASH = "83033f15805774c12a6919828e344b182abc320c01c26c9fed4c81a635e93f96"


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        pytest.param(_FIRST, _FIRST_JSON, id="automatic"),
        pytest.param(_SECOND, _SECOND_JSON, id="manual"),
    ],
)
def test_rn33_canonical_json_is_the_fixed_literal(event: AuditEvent, expected: str) -> None:
    # Act / Assert: sorted keys, no spaces, explicit nulls, UTC instant with microseconds + Z
    assert canonical_json(event) == expected


@pytest.mark.parametrize(
    ("event", "literal_json", "expected"),
    [
        pytest.param(_FIRST, _FIRST_JSON, _FIRST_HASH, id="automatic"),
        pytest.param(_SECOND, _SECOND_JSON, _SECOND_HASH, id="manual"),
    ],
)
def test_rn33_hash_is_sha256_of_previous_hash_and_canonical_json(
    event: AuditEvent, literal_json: str, expected: str
) -> None:
    # Arrange: the literal recomputed without the implementation (UTF-8, not ASCII escapes)
    independent = hashlib.sha256((event.previous_hash + literal_json).encode("utf-8")).hexdigest()
    # Act
    computed = audit_event_hash(event)
    # Assert
    assert independent == expected
    assert computed == expected


def test_rn33_canonical_json_is_utf8_without_ascii_escapes() -> None:
    # Act / Assert: "ó" and "ê" are kept as characters (two UTF-8 bytes each), not \\u00f3
    assert "após conferência" in canonical_json(_SECOND)
    assert "\\u00" not in canonical_json(_SECOND)


@pytest.mark.parametrize(
    ("instant", "expected"),
    [
        pytest.param(
            datetime(2026, 11, 30, 12, 0, tzinfo=UTC),
            "2026-11-30T12:00:00.000000Z",
            id="zero-micro",
        ),
        pytest.param(datetime(1, 1, 1, tzinfo=UTC), "0001-01-01T00:00:00.000000Z", id="year-1"),
        pytest.param(
            datetime(2026, 1, 1, 1, 59, 59, 999999, tzinfo=timezone(timedelta(hours=2))),
            "2025-12-31T23:59:59.999999Z",
            id="offset-crosses-year",
        ),
    ],
)
def test_rn33_rn40_instant_is_iso_8601_utc_with_microseconds_and_z(
    instant: datetime, expected: str
) -> None:
    # Act
    text = canonical_json(make_audit_event(occurred_at=instant))
    # Assert
    assert f'"occurred_at":"{expected}"' in text


def test_rn33_stored_hash_is_not_part_of_its_own_input() -> None:
    # Act / Assert
    assert '"hash"' not in canonical_json(_FIRST).replace('"previous_hash"', "")
    assert audit_event_hash(replace(_FIRST, hash="cd" * 32)) == _FIRST_HASH


# ---------------------------------------------------------------- properties

_HEX = st.text("0123456789abcdef", min_size=64, max_size=64)
_TEXT = st.text(
    st.characters(exclude_categories=["Cs"], exclude_characters="\x00"), min_size=1
).filter(str.strip)
_INSTANT = st.datetimes(
    min_value=datetime(2000, 1, 1),  # noqa: DTZ001 - bounds of the strategy, naive by API
    max_value=datetime(2100, 1, 1),  # noqa: DTZ001
    timezones=st.just(UTC),
)


@st.composite
def _events(draw: st.DrawFn) -> AuditEvent:
    event_type = draw(st.sampled_from(AuditEventType))
    reason = draw(_TEXT if event_type.is_manual else st.none() | _TEXT)
    return AuditEvent(
        event_id=draw(st.uuids()),
        event_type=event_type,
        entity_type=AuditEntityType.RESULTADO_CONCILIACAO,
        entity_id=draw(st.uuids()),
        previous_state=draw(st.none() | st.sampled_from(ReconciliationStatus)),
        new_state=draw(st.sampled_from(ReconciliationStatus)),
        reason=reason,
        author=draw(_TEXT),
        occurred_at=draw(_INSTANT),
        correlation_id=draw(st.uuids()),
        previous_hash=draw(_HEX),
        hash=draw(_HEX),
    )


_HASHED_FIELDS = [
    "event_id",
    "event_type",
    "entity_id",
    "previous_state",
    "new_state",
    "reason",
    "author",
    "occurred_at",
    "correlation_id",
    "previous_hash",
]


@given(event=_events())
def test_rn33_hash_is_deterministic(event: AuditEvent) -> None:
    # Arrange: an equal event rebuilt field by field, not the same object
    rebuilt = replace(event)
    # Act / Assert
    assert audit_event_hash(rebuilt) == audit_event_hash(event)
    assert canonical_json(rebuilt) == canonical_json(event)


@given(event=_events(), other=_events(), field=st.sampled_from(_HASHED_FIELDS))
def test_rn33_hash_changes_with_every_field(
    event: AuditEvent, other: AuditEvent, field: str
) -> None:
    # Arrange: `event` with a single field taken from `other`
    assume(getattr(event, field) != getattr(other, field))
    changes: dict[str, Any] = {field: getattr(other, field)}
    try:
        changed = replace(event, **changes)
    except InvalidAuditEventError:
        assume(False)  # e.g. a manual type taken by an event without reason
        raise
    # Act / Assert
    assert audit_event_hash(changed) != audit_event_hash(event)


@given(event=_events(), hours=st.integers(min_value=-12, max_value=14))
def test_rn33_rn40_same_instant_in_another_offset_has_the_same_hash(
    event: AuditEvent, hours: int
) -> None:
    # Arrange
    shifted = event.occurred_at.astimezone(timezone(timedelta(hours=hours)))
    # Act / Assert
    assert audit_event_hash(replace(event, occurred_at=shifted)) == audit_event_hash(event)


@given(event=_events(), stored_hash=_HEX)
def test_rn33_hash_does_not_depend_on_the_stored_hash(event: AuditEvent, stored_hash: str) -> None:
    # Act / Assert
    assert audit_event_hash(replace(event, hash=stored_hash)) == audit_event_hash(event)
