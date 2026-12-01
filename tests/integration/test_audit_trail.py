"""Audit trail end to end on PostgreSQL 17: append, read back, verify, tamper (RN-31 to RN-33).

- Round trip: an event appended by `AppendAuditEvent` and read back through another session
  (in another time zone) gives the same canonical JSON and the same hash (RN-33, RN-40).
- Tampering: rows are changed with direct SQL after disabling the append-only trigger
  **inside the test transaction only** (it is enabled again before the commit); then
  `VerifyAuditChain` points at the first inconsistent event. A row that passes the CHECKs
  of the table but cannot be read as a valid event (author only with U+00A0, instant
  ``'infinity'`` or out of the years 1 to 9999) is reported as ``INVALID_CONTENT``, never
  raised (ADR-0015).
- Concurrency: two transactions appending at the same time produce one intact chain, without
  a fork: the second one waits on the advisory lock of the first (``pg_advisory_xact_lock``).

These tests commit for real; the `engine` fixture empties the tables at the end.
"""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.application.audit import (
    AppendAuditEvent,
    AuditChainIssue,
    AuditChainVerification,
    NewAuditEvent,
    VerifyAuditChain,
    audit_event_hash,
    canonical_json,
)
from conciliacao.application.ports import UnitOfWork
from conciliacao.domain.audit import (
    GENESIS_HASH,
    SYSTEM_AUTHOR,
    AuditEntityType,
    AuditEvent,
    AuditEventType,
)
from conciliacao.domain.reconciliation import ReconciliationStatus
from conciliacao.infrastructure.db.session import create_session_factory
from conciliacao.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWork
from tests.fakes.clock import FakeClock
from tests.fakes.ids import SequentialIdGenerator
from tests.integration.concurrency import (
    RESULT_TIMEOUT_SECONDS,
    ConcurrentUnitOfWork,
    Pause,
    wait_until_backend_waits_on_a_lock,
)

pytestmark = pytest.mark.integration

_START = datetime(2026, 11, 30, 1, 30, 0, 123456, tzinfo=UTC)
_AUTOMATIC = NewAuditEvent(
    event_type=AuditEventType.TRANSICAO_AUTOMATICA,
    entity_type=AuditEntityType.RESULTADO_CONCILIACAO,
    entity_id=UUID(int=100, version=4),
    previous_state=ReconciliationStatus.PENDENTE,
    new_state=ReconciliationStatus.DUPLICADO,
    reason=None,
    author=SYSTEM_AUTHOR,
    correlation_id=UUID(int=200, version=4),
)
_MANUAL = replace(
    _AUTOMATIC,
    event_type=AuditEventType.RESOLUCAO,
    previous_state=ReconciliationStatus.DUPLICADO,
    new_state=ReconciliationStatus.CONCILIADO,
    reason='cobrança "duplicada" estornada pela origem — ação nº 7 🙂',
    author="analista.financeiro",
)
_INTACT = AuditChainVerification(intact=True, event_id=None, position=None, issue=None)
_TRIGGER = "audit_events_append_only"


@pytest.fixture
def uow(session_factory: sessionmaker[Session]) -> SqlAlchemyUnitOfWork:
    return SqlAlchemyUnitOfWork(session_factory)


def _append(uow: UnitOfWork, *changes: NewAuditEvent, first_id: int = 1) -> tuple[AuditEvent, ...]:
    """Append `changes` in one committed transaction, one microsecond apart."""
    append = AppendAuditEvent(
        FakeClock(_START, step=timedelta(microseconds=1)), SequentialIdGenerator(first_id)
    )
    with uow:
        events = tuple(append.apply(uow, change) for change in changes)
        uow.commit()
    return events


def _stored(uow: UnitOfWork) -> tuple[AuditEvent, ...]:
    with uow:
        return uow.audit_events.list_all()


# ---------------------------------------------------------------- round trip


@pytest.fixture
def sao_paulo_uow(engine: Engine, database_url: str) -> Iterator[SqlAlchemyUnitOfWork]:
    """Unit of work whose sessions use the time zone America/Sao_Paulo (UTC-03:00)."""
    del engine  # requested only for its cleanup at the end of the test
    other = create_engine(database_url, connect_args={"options": "-c timezone=America/Sao_Paulo"})
    try:
        yield SqlAlchemyUnitOfWork(create_session_factory(other))
    finally:
        other.dispose()


def test_rn33_rn40_event_read_back_gives_the_same_canonical_json_and_hash(
    uow: SqlAlchemyUnitOfWork, sao_paulo_uow: SqlAlchemyUnitOfWork
) -> None:
    # Arrange: 01:30:00.123456 UTC is still the day before in Sao Paulo
    appended = _append(uow, _AUTOMATIC, _MANUAL)
    # Act
    stored = _stored(sao_paulo_uow)
    # Assert: the instant comes back in UTC, with its microseconds
    assert stored == appended
    assert [event.occurred_at for event in stored] == [_START, _START + timedelta(microseconds=1)]
    assert all(event.occurred_at.tzinfo is UTC for event in stored)
    assert [canonical_json(event) for event in stored] == [
        canonical_json(event) for event in appended
    ]
    assert [audit_event_hash(event) for event in stored] == [event.hash for event in appended]
    assert '"occurred_at":"2026-11-30T01:30:00.123456Z"' in canonical_json(stored[0])
    assert VerifyAuditChain(sao_paulo_uow).execute() == _INTACT


def test_rn40_database_returns_the_instant_in_the_session_time_zone(
    uow: SqlAlchemyUnitOfWork, database_url: str
) -> None:
    # Arrange
    _append(uow, _AUTOMATIC)
    other = create_engine(database_url, connect_args={"options": "-c timezone=America/Sao_Paulo"})
    # Act: what the driver hands to the mapper before the domain converts it to UTC
    with other.connect() as conn:
        raw = conn.execute(text("SELECT occurred_at FROM audit_events")).scalar_one()
    other.dispose()
    # Assert
    assert raw.utcoffset() == timedelta(hours=-3)
    assert raw == _START


def test_rn33_chain_continues_across_transactions_and_stays_intact(
    uow: SqlAlchemyUnitOfWork,
) -> None:
    # Arrange
    (first,) = _append(uow, _AUTOMATIC)
    # Act
    (second, third) = _append(uow, _MANUAL, _AUTOMATIC, first_id=10)
    # Assert
    assert first.previous_hash == GENESIS_HASH
    assert (second.previous_hash, third.previous_hash) == (first.hash, second.hash)
    assert _stored(uow) == (first, second, third)
    assert VerifyAuditChain(uow).execute() == _INTACT


def test_rn33_empty_chain_in_the_database_is_intact(uow: SqlAlchemyUnitOfWork) -> None:
    # Act / Assert
    assert VerifyAuditChain(uow).execute() == _INTACT


# ---------------------------------------------------------------- tampering


def _tamper(engine: Engine, statement: str, **params: object) -> None:
    """Run `statement` with the trigger disabled only inside this transaction."""
    with engine.begin() as conn:
        conn.execute(text(f"ALTER TABLE audit_events DISABLE TRIGGER {_TRIGGER}"))
        conn.execute(text(statement), params)
        conn.execute(text(f"ALTER TABLE audit_events ENABLE TRIGGER {_TRIGGER}"))


def _trigger_state(engine: Engine) -> str:
    with engine.connect() as conn:
        return str(
            conn.execute(
                text("SELECT tgenabled FROM pg_trigger WHERE tgname = :name"), {"name": _TRIGGER}
            ).scalar_one()
        )


@pytest.mark.parametrize(
    ("statement", "expected", "position", "issue"),
    [
        pytest.param(
            "UPDATE audit_events SET reason = 'motivo trocado' WHERE event_id = :second",
            "second",
            2,
            AuditChainIssue.HASH_MISMATCH,
            id="reason",
        ),
        pytest.param(
            "UPDATE audit_events SET new_state = 'DIVERGENTE' WHERE event_id = :second",
            "second",
            2,
            AuditChainIssue.HASH_MISMATCH,
            id="new-state",
        ),
        pytest.param(
            "UPDATE audit_events SET occurred_at = occurred_at + interval '1 microsecond' "
            "WHERE event_id = :second",
            "second",
            2,
            AuditChainIssue.HASH_MISMATCH,
            id="instant-one-microsecond",
        ),
        pytest.param(
            "UPDATE audit_events SET author = 'sistema' WHERE event_id = :second",
            "second",
            2,
            AuditChainIssue.HASH_MISMATCH,
            id="author",
        ),
        pytest.param(
            "UPDATE audit_events SET previous_hash = repeat('c', 64) WHERE event_id = :third",
            "third",
            3,
            AuditChainIssue.PREVIOUS_HASH_MISMATCH,
            id="previous-hash",
        ),
        pytest.param(
            "UPDATE audit_events SET previous_hash = '1' || repeat('0', 63) "
            "WHERE event_id = :first",
            "first",
            1,
            AuditChainIssue.INVALID_GENESIS,
            id="genesis",
        ),
        pytest.param(
            # The third event becomes the second row: its link points to the deleted one.
            "DELETE FROM audit_events WHERE event_id = :second",
            "third",
            2,
            AuditChainIssue.PREVIOUS_HASH_MISMATCH,
            id="deleted-in-the-middle",
        ),
    ],
)
def test_rn33_tampering_in_the_database_is_detected_at_the_first_inconsistent_event(
    engine: Engine,
    uow: SqlAlchemyUnitOfWork,
    statement: str,
    expected: str,
    position: int,
    issue: AuditChainIssue,
) -> None:
    # Arrange
    first, second, third = _append(uow, _AUTOMATIC, _MANUAL, _AUTOMATIC)
    ids = {"first": first.event_id, "second": second.event_id, "third": third.event_id}
    _tamper(engine, statement, **ids)
    # Act
    verification = VerifyAuditChain(uow).execute()
    # Assert: the expected event at `position` of the tampered table; the trigger is back on
    assert verification == AuditChainVerification(
        intact=False, event_id=ids[expected], position=position, issue=issue
    )
    assert _trigger_state(engine) == "O"


@pytest.mark.parametrize(
    "statement",
    [
        # Pass the CHECKs of the table, fail the domain validation (ADR-0015).
        pytest.param(
            r"UPDATE audit_events SET author = E'\u00a0' WHERE event_id = :second",
            id="author-nbsp-only",
        ),
        pytest.param(
            r"UPDATE audit_events SET reason = E'\u00a0\u00a0' WHERE event_id = :second",
            id="reason-nbsp-only",
        ),
        # Cannot even be loaded by the driver as a Python datetime.
        pytest.param(
            "UPDATE audit_events SET occurred_at = 'infinity' WHERE event_id = :second",
            id="instant-infinity",
        ),
        pytest.param(
            "UPDATE audit_events SET occurred_at = '-infinity' WHERE event_id = :second",
            id="instant-minus-infinity",
        ),
        pytest.param(
            "UPDATE audit_events SET occurred_at = '10000-01-01 00:00:00+00' "
            "WHERE event_id = :second",
            id="instant-year-10000",
        ),
        pytest.param(
            "UPDATE audit_events SET occurred_at = '0001-12-31 23:59:59+00 BC' "
            "WHERE event_id = :second",
            id="instant-before-year-1",
        ),
    ],
)
def test_rn33_tampered_row_that_cannot_be_read_is_reported_as_invalid_content(
    engine: Engine, uow: SqlAlchemyUnitOfWork, statement: str
) -> None:
    # Arrange
    first, second, third = _append(uow, _AUTOMATIC, _MANUAL, _AUTOMATIC)
    _tamper(engine, statement, first=first.event_id, second=second.event_id, third=third.event_id)
    # Act
    verification = VerifyAuditChain(uow).execute()
    # Assert: located like any other inconsistency, never an exception nor "intact"
    assert verification == AuditChainVerification(
        intact=False,
        event_id=second.event_id,
        position=2,
        issue=AuditChainIssue.INVALID_CONTENT,
    )


@pytest.mark.parametrize(
    "instant",
    [
        pytest.param("0001-01-01 00:00:00+00", id="first-instant-in-utc"),
        pytest.param("9999-12-31 23:59:59.999999+00", id="last-instant-in-utc"),
    ],
)
def test_rn33_rn40_tampered_instant_at_the_limits_is_read_and_reported_as_hash_mismatch(
    engine: Engine,
    uow: SqlAlchemyUnitOfWork,
    sao_paulo_uow: SqlAlchemyUnitOfWork,
    instant: str,
) -> None:
    # Arrange: still representable in UTC, even if not in the session time zone (UTC-03:00)
    _first, second, _third = _append(uow, _AUTOMATIC, _MANUAL, _AUTOMATIC)
    _tamper(
        engine,
        "UPDATE audit_events SET occurred_at = CAST(:instant AS timestamptz) "
        "WHERE event_id = :second",
        instant=instant,
        second=second.event_id,
    )
    # Act
    verification = VerifyAuditChain(sao_paulo_uow).execute()
    # Assert
    assert verification == AuditChainVerification(
        intact=False,
        event_id=second.event_id,
        position=2,
        issue=AuditChainIssue.HASH_MISMATCH,
    )


def test_rn33_tampered_event_with_recomputed_hash_is_detected_at_the_next_event(
    engine: Engine, uow: SqlAlchemyUnitOfWork
) -> None:
    # Arrange: the attacker rewrites the 2nd event and its hash consistently
    first, second, third = _append(uow, _AUTOMATIC, _MANUAL, _AUTOMATIC)
    forged = replace(second, reason="outro motivo")
    forged = replace(forged, hash=audit_event_hash(forged))
    _tamper(
        engine,
        "UPDATE audit_events SET reason = :reason, hash = :hash WHERE event_id = :event_id",
        reason=forged.reason,
        hash=forged.hash,
        event_id=second.event_id,
    )
    # Act
    verification = VerifyAuditChain(uow).execute()
    # Assert
    assert verification == AuditChainVerification(
        intact=False,
        event_id=third.event_id,
        position=3,
        issue=AuditChainIssue.PREVIOUS_HASH_MISMATCH,
    )
    assert first.previous_hash == GENESIS_HASH


def test_rn33_removing_the_last_event_is_not_detectable_by_the_chain(
    engine: Engine, uow: SqlAlchemyUnitOfWork
) -> None:
    # Characterization of a known limit (ADR-0014): without an external anchor, the chain
    # cannot tell a removed tail from a shorter trail; the trigger is the defense here.
    # Arrange
    _first, _second, third = _append(uow, _AUTOMATIC, _MANUAL, _AUTOMATIC)
    _tamper(engine, "DELETE FROM audit_events WHERE event_id = :third", third=third.event_id)
    # Act
    verification = VerifyAuditChain(uow).execute()
    # Assert
    assert verification == _INTACT
    assert _trigger_state(engine) == "O"


# ---------------------------------------------------------------- concurrency


class _PausedAppend:
    """Appends one event, pauses with the chain lock held, then commits (or not)."""

    def __init__(self, uow: UnitOfWork, pause: Pause, *, commit: bool = True) -> None:
        self.uow = uow
        self.pause = pause
        self.commit = commit

    def __call__(self) -> AuditEvent:
        append = AppendAuditEvent(FakeClock(_START), SequentialIdGenerator(1))
        with self.uow:
            event = append.apply(self.uow, _AUTOMATIC)
            self.pause()
            if self.commit:
                self.uow.commit()
        return event


def _append_one(uow: UnitOfWork) -> AuditEvent:
    append = AppendAuditEvent(FakeClock(_START + timedelta(seconds=1)), SequentialIdGenerator(50))
    with uow:
        event = append.apply(uow, _MANUAL)
        uow.commit()
    return event


def _wait_event(engine: Engine, pid: int) -> str | None:
    with engine.connect() as conn:
        value = conn.execute(
            text("SELECT wait_event FROM pg_stat_activity WHERE pid = :pid"), {"pid": pid}
        ).scalar_one_or_none()
    return None if value is None else str(value)


@pytest.mark.parametrize("first_commits", [True, False], ids=["first-commits", "first-rolls-back"])
def test_rn33_concurrent_appends_form_a_single_intact_chain(
    engine: Engine,
    uow: SqlAlchemyUnitOfWork,
    concurrent: ConcurrentUnitOfWork,
    first_commits: bool,
) -> None:
    # Arrange
    pause = Pause()
    with ThreadPoolExecutor(max_workers=2) as executor:
        try:
            # Act: the first holds the chain lock with its event uncommitted; the second
            # reaches the database and waits on that advisory lock
            first = executor.submit(_PausedAppend(uow, pause, commit=first_commits))
            pause.wait_until_reached()
            second = executor.submit(_append_one, concurrent.uow)
            wait_until_backend_waits_on_a_lock(engine, concurrent.pid)
            waiting_on = _wait_event(engine, concurrent.pid)
        finally:
            pause.release.set()
        first_event = first.result(RESULT_TIMEOUT_SECONDS)
        second_event = second.result(RESULT_TIMEOUT_SECONDS)
    # Assert: no fork; the second chains on what the first committed (or on the genesis)
    assert waiting_on == "advisory"
    expected_previous = first_event.hash if first_commits else GENESIS_HASH
    assert second_event.previous_hash == expected_previous
    assert _stored(uow) == ((first_event, second_event) if first_commits else (second_event,))
    assert VerifyAuditChain(uow).execute() == _INTACT


def test_rn33_offset_instant_from_the_clock_round_trips(uow: SqlAlchemyUnitOfWork) -> None:
    # Arrange: a clock answering in -03:00 (still aware): the event keeps the UTC instant
    brasilia = timezone(timedelta(hours=-3))
    append = AppendAuditEvent(
        FakeClock(datetime(2026, 11, 29, 22, 30, 0, 123456, tzinfo=brasilia)),
        SequentialIdGenerator(),
    )
    with uow:
        event = append.apply(uow, _AUTOMATIC)
        uow.commit()
    # Act
    (stored,) = _stored(uow)
    # Assert
    assert stored == event
    assert stored.occurred_at == _START
    assert stored.hash == audit_event_hash(stored)
