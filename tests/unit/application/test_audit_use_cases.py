"""Use cases of the audit trail with in-memory fakes (RN-31 to RN-33).

- `AppendAuditEvent`: takes the instant from the `Clock` port and the identifier from the
  `IdGenerator` port, chains the event to the last one (64 zeros for the first) and stores
  it in the open unit of work, without committing.
- `VerifyAuditChain`: recomputes the whole chain in insertion order and points at the first
  inconsistent event; an intact or empty chain is reported as intact.
- `ListAuditEvents`: every event in insertion order.
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from conciliacao.application.audit import (
    AppendAuditEvent,
    AuditChainIssue,
    AuditChainVerification,
    ListAuditEvents,
    NewAuditEvent,
    VerifyAuditChain,
    audit_event_hash,
    verify_audit_chain,
)
from conciliacao.application.ports import UnreadableAuditEvent
from conciliacao.domain.audit import (
    GENESIS_HASH,
    SYSTEM_AUTHOR,
    AuditEntityType,
    AuditEvent,
    AuditEventType,
)
from conciliacao.domain.errors import InvalidAuditEventError
from conciliacao.domain.reconciliation import ReconciliationStatus
from tests.fakes.clock import FakeClock
from tests.fakes.ids import SequentialIdGenerator
from tests.fakes.unit_of_work import FakeUnitOfWork

_START = datetime(2026, 11, 30, 12, 0, 0, 500000, tzinfo=UTC)
_CORRELATION_ID = UUID("9b2f6c1e-4d3a-4f8b-9c7d-1e2f3a4b5c6d")
_AUTOMATIC = NewAuditEvent(
    event_type=AuditEventType.TRANSICAO_AUTOMATICA,
    entity_type=AuditEntityType.RESULTADO_CONCILIACAO,
    entity_id=UUID(int=100),
    previous_state=ReconciliationStatus.PENDENTE,
    new_state=ReconciliationStatus.DIVERGENTE,
    reason=None,
    author=SYSTEM_AUTHOR,
    correlation_id=_CORRELATION_ID,
)
_MANUAL = replace(
    _AUTOMATIC,
    event_type=AuditEventType.AJUSTE,
    previous_state=ReconciliationStatus.DIVERGENTE,
    new_state=ReconciliationStatus.CONCILIADO,
    reason="diferença aceita pela área financeira",
    author="analista",
)


def _append(*changes: NewAuditEvent) -> tuple[FakeUnitOfWork, tuple[AuditEvent, ...]]:
    """Append `changes` in one committed transaction, one second apart."""
    uow = FakeUnitOfWork()
    append = AppendAuditEvent(FakeClock(_START, step=timedelta(seconds=1)), SequentialIdGenerator())
    with uow:
        events = tuple(append.apply(uow, change) for change in changes)
        uow.commit()
    return uow, events


def _stored(uow: FakeUnitOfWork) -> tuple[AuditEvent, ...]:
    with uow:
        return uow.audit_events.list_all()


# ---------------------------------------------------------------- AppendAuditEvent


def test_rn31_rn33_first_event_takes_ports_values_and_the_genesis_hash() -> None:
    # Act
    _, (event,) = _append(_AUTOMATIC)
    # Assert
    assert event.event_id == UUID("00000000-0000-4000-8000-000000000001")
    assert event.occurred_at == _START
    assert event.previous_hash == GENESIS_HASH
    assert event.hash == audit_event_hash(event)
    assert (event.event_type, event.entity_id, event.author, event.reason) == (
        AuditEventType.TRANSICAO_AUTOMATICA,
        UUID(int=100),
        SYSTEM_AUTHOR,
        None,
    )
    assert (event.previous_state, event.new_state, event.correlation_id) == (
        ReconciliationStatus.PENDENTE,
        ReconciliationStatus.DIVERGENTE,
        _CORRELATION_ID,
    )


def test_rn33_next_event_points_to_the_hash_of_the_last_one() -> None:
    # Act
    _, (first, second, third) = _append(_AUTOMATIC, _MANUAL, _AUTOMATIC)
    # Assert
    assert second.previous_hash == first.hash
    assert third.previous_hash == second.hash
    assert len({first.hash, second.hash, third.hash}) == 3
    assert (second.event_id, second.occurred_at) == (
        UUID("00000000-0000-4000-8000-000000000002"),
        _START + timedelta(seconds=1),
    )


def test_rn32_rn33_events_are_stored_in_insertion_order() -> None:
    # Act
    uow, events = _append(_AUTOMATIC, _MANUAL)
    # Assert
    assert _stored(uow) == events


def test_rn33_chain_continues_across_transactions() -> None:
    # Arrange
    uow, (first,) = _append(_AUTOMATIC)
    append = AppendAuditEvent(FakeClock(_START), SequentialIdGenerator(start=50))
    # Act
    with uow:
        second = append.apply(uow, _MANUAL)
        uow.commit()
    # Assert
    assert second.previous_hash == first.hash
    assert _stored(uow) == (first, second)


def test_rn33_append_does_not_commit() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    append = AppendAuditEvent(FakeClock(_START), SequentialIdGenerator())
    # Act: the caller's transaction ends without commit
    with uow:
        append.apply(uow, _AUTOMATIC)
    # Assert
    assert _stored(uow) == ()


@pytest.mark.parametrize(
    "event_type", [AuditEventType.AJUSTE, AuditEventType.RESOLUCAO, AuditEventType.ESTORNO]
)
def test_rn30_rn31_manual_event_without_reason_is_rejected_and_not_stored(
    event_type: AuditEventType,
) -> None:
    # Arrange
    uow = FakeUnitOfWork()
    append = AppendAuditEvent(FakeClock(_START), SequentialIdGenerator())
    # Act / Assert
    with uow:
        with pytest.raises(InvalidAuditEventError, match="reason"):
            append.apply(uow, replace(_MANUAL, event_type=event_type, reason=None))
        assert uow.audit_events.list_all() == ()


def test_rn40_naive_instant_from_the_clock_is_rejected() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    naive = datetime(2026, 11, 30, 12, 0)  # noqa: DTZ001 - the case under test
    append = AppendAuditEvent(FakeClock(naive), SequentialIdGenerator())
    # Act / Assert
    with uow, pytest.raises(InvalidAuditEventError, match="occurred_at"):
        append.apply(uow, _AUTOMATIC)


# ---------------------------------------------------------------- VerifyAuditChain

_INTACT = AuditChainVerification(intact=True, event_id=None, position=None, issue=None)


def test_rn33_empty_chain_is_intact() -> None:
    # Act / Assert
    assert verify_audit_chain(()) == _INTACT
    assert VerifyAuditChain(FakeUnitOfWork()).execute() == _INTACT


def test_rn33_chain_built_by_append_is_intact() -> None:
    # Arrange
    uow, _ = _append(_AUTOMATIC, _MANUAL, _AUTOMATIC, _MANUAL)
    # Act / Assert
    assert VerifyAuditChain(uow).execute() == _INTACT


def test_rn33_single_event_chain_is_intact() -> None:
    # Arrange
    _, events = _append(_AUTOMATIC)
    # Act / Assert
    assert verify_audit_chain(events) == _INTACT


def _broken(position: int, event: AuditEvent, issue: AuditChainIssue) -> AuditChainVerification:
    return AuditChainVerification(
        intact=False, event_id=event.event_id, position=position, issue=issue
    )


def test_rn33_tampered_content_in_the_middle_is_the_first_inconsistent_event() -> None:
    # Arrange: the reason of the 2nd event changed, its stored hash kept
    _, (first, second, third) = _append(_AUTOMATIC, _MANUAL, _AUTOMATIC)
    tampered = replace(second, reason="outro motivo")
    # Act
    verification = verify_audit_chain((first, tampered, third))
    # Assert
    assert verification == _broken(2, second, AuditChainIssue.HASH_MISMATCH)


def test_rn33_tampered_event_with_recomputed_hash_breaks_the_next_link() -> None:
    # Arrange: the attacker also recomputes the hash of the 2nd event
    _, (first, second, third) = _append(_AUTOMATIC, _MANUAL, _AUTOMATIC)
    tampered = replace(second, author="outra pessoa")
    tampered = replace(tampered, hash=audit_event_hash(tampered))
    # Act
    verification = verify_audit_chain((first, tampered, third))
    # Assert
    assert verification == _broken(3, third, AuditChainIssue.PREVIOUS_HASH_MISMATCH)


def test_rn33_previous_hash_not_matching_the_previous_event_is_detected() -> None:
    # Arrange: the 3rd event points elsewhere (and its own hash is recomputed)
    _, (first, second, third) = _append(_AUTOMATIC, _MANUAL, _AUTOMATIC)
    relinked = replace(third, previous_hash="cd" * 32)
    relinked = replace(relinked, hash=audit_event_hash(relinked))
    # Act
    verification = verify_audit_chain((first, second, relinked))
    # Assert
    assert verification == _broken(3, third, AuditChainIssue.PREVIOUS_HASH_MISMATCH)


def test_rn33_removed_event_in_the_middle_is_detected_at_the_next_one() -> None:
    # Arrange
    _, (first, _second, third) = _append(_AUTOMATIC, _MANUAL, _AUTOMATIC)
    # Act
    verification = verify_audit_chain((first, third))
    # Assert
    assert verification == _broken(2, third, AuditChainIssue.PREVIOUS_HASH_MISMATCH)


def test_rn33_first_event_without_the_64_zeros_is_detected() -> None:
    # Arrange: hash recomputed, so only the genesis link is wrong
    _, (first, second) = _append(_AUTOMATIC, _MANUAL)
    rooted = replace(first, previous_hash="1" + "0" * 63)
    rooted = replace(rooted, hash=audit_event_hash(rooted))
    # Act
    verification = verify_audit_chain((rooted, replace(second, previous_hash=rooted.hash)))
    # Assert
    assert verification == _broken(1, first, AuditChainIssue.INVALID_GENESIS)


def test_rn33_only_the_first_of_several_inconsistencies_is_reported() -> None:
    # Arrange
    _, (first, second, third) = _append(_AUTOMATIC, _MANUAL, _AUTOMATIC)
    # Act
    verification = verify_audit_chain(
        (first, replace(second, reason="x"), replace(third, author="y"))
    )
    # Assert
    assert verification == _broken(2, second, AuditChainIssue.HASH_MISMATCH)


def test_rn33_verify_reads_the_chain_from_the_unit_of_work() -> None:
    # Arrange: a tampered event written straight into the committed fake state
    uow, (_first, second) = _append(_AUTOMATIC, _MANUAL)
    with uow:
        uow.audit_events.records[1] = replace(second, new_state=ReconciliationStatus.DUPLICADO)
        uow.commit()
    # Act / Assert
    assert VerifyAuditChain(uow).execute() == _broken(2, second, AuditChainIssue.HASH_MISMATCH)


def test_rn33_unreadable_event_is_reported_as_invalid_content_at_its_position() -> None:
    # Arrange: the 2nd row could not be rebuilt as an `AuditEvent` (tampered content)
    _, (first, second, third) = _append(_AUTOMATIC, _MANUAL, _AUTOMATIC)
    # Act
    verification = verify_audit_chain((first, UnreadableAuditEvent(second.event_id), third))
    # Assert
    assert verification == _broken(2, second, AuditChainIssue.INVALID_CONTENT)


def test_rn33_unreadable_first_event_is_reported_as_invalid_content() -> None:
    # Arrange
    _, (first, second) = _append(_AUTOMATIC, _MANUAL)
    # Act
    verification = verify_audit_chain((UnreadableAuditEvent(first.event_id), second))
    # Assert
    assert verification == _broken(1, first, AuditChainIssue.INVALID_CONTENT)


def test_rn33_inconsistency_before_an_unreadable_event_is_the_one_reported() -> None:
    # Arrange
    _, (first, second, third) = _append(_AUTOMATIC, _MANUAL, _AUTOMATIC)
    # Act
    verification = verify_audit_chain(
        (first, replace(second, reason="x"), UnreadableAuditEvent(third.event_id))
    )
    # Assert
    assert verification == _broken(2, second, AuditChainIssue.HASH_MISMATCH)


# ---------------------------------------------------------------- ListAuditEvents


def test_rn32_list_audit_events_returns_every_event_in_insertion_order() -> None:
    # Arrange
    uow, events = _append(_MANUAL, _AUTOMATIC)
    # Act / Assert
    assert ListAuditEvents(uow).execute() == events
    assert ListAuditEvents(FakeUnitOfWork()).execute() == ()
