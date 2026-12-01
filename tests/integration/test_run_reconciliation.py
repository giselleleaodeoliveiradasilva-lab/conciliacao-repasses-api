"""`RunReconciliation` and the results repository on PostgreSQL 17 (RN-23, RN-30 to RN-33).

- End to end: results and automatic events written in one transaction; a rerun without new
  data writes nothing (RN-23); the chain stays intact (RN-33).
- Concurrency between runs: the second run waits on the run lock (advisory lock
  ``RECONCILIATION_RUN_LOCK_KEY``) before reading anything, so it sees what the first one
  committed (ADR-0015).
- Concurrency with a writer that does not take the run lock: the history never forks; the
  slower insert fails on the linear-history constraints and comes out as
  `StaleReconciliationResultError`; other integrity errors are not translated.

These tests commit for real; the `engine` fixture empties the tables at the end.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.application.audit import (
    AuditChainVerification,
    VerifyAuditChain,
)
from conciliacao.application.ports import UnitOfWork
from conciliacao.application.reconciliation import KeyOutcome, ReconciledKey, RunReconciliation
from conciliacao.domain.audit import AuditEvent
from conciliacao.domain.errors import InvalidAuditEventError, StaleReconciliationResultError
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus
from conciliacao.domain.stored_result import StoredReconciliationResult
from conciliacao.infrastructure.db.repositories import (
    AUDIT_CHAIN_LOCK_KEY,
    RECONCILIATION_RUN_LOCK_KEY,
)
from conciliacao.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWork
from tests.builders import make_contract, make_ledger_entry, make_settlement, make_stored_result
from tests.fakes.clock import FakeClock
from tests.fakes.ids import SequentialIdGenerator
from tests.integration.concurrency import (
    RESULT_TIMEOUT_SECONDS,
    ConcurrentUnitOfWork,
    Pause,
    wait_until_backend_waits_on_a_lock,
)

pytestmark = pytest.mark.integration

_NOW = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
_LAST_DAY = date(2026, 3, 13)
_CORRELATION_ID = UUID(int=900, version=4)
_KEY = MatchKey("ACQUIRER_A", "TX-1")
_ORPHAN_KEY = MatchKey("ACQUIRER_A", "TX-2")
_INTACT = AuditChainVerification(intact=True, event_id=None, position=None, issue=None)


@pytest.fixture
def uow(session_factory: sessionmaker[Session]) -> SqlAlchemyUnitOfWork:
    return SqlAlchemyUnitOfWork(session_factory)


def _seed(uow: UnitOfWork) -> None:
    """TX-1: CONCILIADO pair; TX-2: entry without settlement (PENDENTE until 2026-03-13)."""
    with uow:
        uow.contracts.add(make_contract())
        uow.ledger_entries.add(make_ledger_entry())
        uow.ledger_entries.add(make_ledger_entry(transaction_id="TX-2"))
        uow.settlements.add(make_settlement())
        uow.commit()


def _results(uow: UnitOfWork) -> tuple[StoredReconciliationResult, ...]:
    with uow:
        return uow.reconciliation_results.list_all()


def _events(uow: UnitOfWork) -> tuple[AuditEvent, ...]:
    with uow:
        return uow.audit_events.list_all()


def _id(n: int) -> UUID:
    return UUID(int=n, version=4)


# ---------------------------------------------------------------- end to end


def test_rn23_rn31_run_writes_results_and_events_and_a_rerun_writes_nothing(
    uow: SqlAlchemyUnitOfWork,
) -> None:
    # Arrange
    _seed(uow)
    use_case = RunReconciliation(uow, FakeClock(_NOW), SequentialIdGenerator())
    # Act
    first = use_case.execute(_LAST_DAY, _CORRELATION_ID)
    rerun = use_case.execute(_LAST_DAY, _id(901))
    # Assert: result 1 + event 2 (TX-1), result 3 without event (TX-2 PENDENTE)
    assert first == (
        ReconciledKey(_KEY, ReconciliationStatus.CONCILIADO, KeyOutcome.CREATED),
        ReconciledKey(_ORPHAN_KEY, ReconciliationStatus.PENDENTE, KeyOutcome.CREATED),
    )
    assert rerun == (
        ReconciledKey(_KEY, ReconciliationStatus.CONCILIADO, KeyOutcome.UNCHANGED),
        ReconciledKey(_ORPHAN_KEY, ReconciliationStatus.PENDENTE, KeyOutcome.UNCHANGED),
    )
    assert [result.result_id for result in _results(uow)] == [_id(1), _id(3)]
    (event,) = _events(uow)
    assert (event.entity_id, event.previous_state, event.new_state, event.correlation_id) == (
        _id(1),
        None,
        ReconciliationStatus.CONCILIADO,
        _CORRELATION_ID,
    )
    assert VerifyAuditChain(uow).execute() == _INTACT


def test_rn23_rn13_pendente_transitions_on_postgresql_when_the_window_expires(
    uow: SqlAlchemyUnitOfWork,
) -> None:
    # Arrange
    _seed(uow)
    use_case = RunReconciliation(uow, FakeClock(_NOW), SequentialIdGenerator())
    use_case.execute(_LAST_DAY, _CORRELATION_ID)
    # Act
    outcome = use_case.execute(date(2026, 3, 14), _CORRELATION_ID)
    # Assert: result 4 points to result 3; the second event is about result 4
    assert outcome[1] == ReconciledKey(
        _ORPHAN_KEY, ReconciliationStatus.DIVERGENTE, KeyOutcome.TRANSITIONED
    )
    newest = _results(uow)[-1]
    assert (newest.result_id, newest.previous_result_id, newest.discrepancies) == (
        _id(4),
        _id(3),
        (DiscrepancyType.ORFAO_INTERNO,),
    )
    events = _events(uow)
    assert [(event.entity_id, event.previous_state) for event in events] == [
        (_id(1), None),
        (_id(4), ReconciliationStatus.PENDENTE),
    ]
    assert VerifyAuditChain(uow).execute() == _INTACT


# ---------------------------------------------------------------- concurrent runs


class _PausingClock:
    """`Clock` that pauses on its first call (inside `AppendAuditEvent`, both locks held).

    With `naive`, it then answers a naive instant, so the run fails and rolls back (RN-40).
    """

    def __init__(self, pause: Pause, *, naive: bool = False) -> None:
        self._pause = pause
        self._naive = naive

    def now(self) -> datetime:
        self._pause()
        return _NOW.replace(tzinfo=None) if self._naive else _NOW


def _waited_advisory_keys(engine: Engine, pid: int) -> list[int]:
    """Keys of the advisory locks the backend `pid` is waiting for (64-bit form)."""
    query = text(
        "SELECT (classid::bigint << 32) | objid::bigint FROM pg_locks "
        "WHERE pid = :pid AND locktype = 'advisory' AND NOT granted"
    )
    with engine.connect() as conn:
        return [int(key) for key in conn.execute(query, {"pid": pid}).scalars()]


def _run(
    uow: UnitOfWork, clock: _PausingClock | FakeClock, first_id: int
) -> Callable[[], tuple[ReconciledKey, ...]]:
    use_case = RunReconciliation(uow, clock, SequentialIdGenerator(first_id))
    return lambda: use_case.execute(_LAST_DAY, _CORRELATION_ID)


def test_rn23_concurrent_run_waits_on_the_run_lock_and_sees_the_committed_results(
    engine: Engine, uow: SqlAlchemyUnitOfWork, concurrent: ConcurrentUnitOfWork
) -> None:
    # Arrange
    _seed(uow)
    pause = Pause()
    with ThreadPoolExecutor(max_workers=2) as executor:
        try:
            # Act: the first run holds the run lock and the chain lock, uncommitted
            first = executor.submit(_run(uow, _PausingClock(pause), 1))
            pause.wait_until_reached()
            second = executor.submit(_run(concurrent.uow, FakeClock(_NOW), 100))
            wait_until_backend_waits_on_a_lock(engine, concurrent.pid)
            waited = _waited_advisory_keys(engine, concurrent.pid)
        finally:
            pause.release.set()
        first_outcome = first.result(RESULT_TIMEOUT_SECONDS)
        second_outcome = second.result(RESULT_TIMEOUT_SECONDS)
    # Assert: the second waited on the run lock (not the chain), then changed nothing
    assert waited == [RECONCILIATION_RUN_LOCK_KEY]
    assert first_outcome == (
        ReconciledKey(_KEY, ReconciliationStatus.CONCILIADO, KeyOutcome.CREATED),
        ReconciledKey(_ORPHAN_KEY, ReconciliationStatus.PENDENTE, KeyOutcome.CREATED),
    )
    assert second_outcome == (
        ReconciledKey(_KEY, ReconciliationStatus.CONCILIADO, KeyOutcome.UNCHANGED),
        ReconciledKey(_ORPHAN_KEY, ReconciliationStatus.PENDENTE, KeyOutcome.UNCHANGED),
    )
    assert [result.result_id for result in _results(uow)] == [_id(1), _id(3)]
    assert len(_events(uow)) == 1
    assert VerifyAuditChain(uow).execute() == _INTACT


def test_rn23_concurrent_run_does_the_work_when_the_first_run_rolls_back(
    engine: Engine, uow: SqlAlchemyUnitOfWork, concurrent: ConcurrentUnitOfWork
) -> None:
    # Arrange
    _seed(uow)
    pause = Pause()
    with ThreadPoolExecutor(max_workers=2) as executor:
        try:
            # Act: the first run fails after the pause (naive instant) and rolls back
            first = executor.submit(_run(uow, _PausingClock(pause, naive=True), 1))
            pause.wait_until_reached()
            second = executor.submit(_run(concurrent.uow, FakeClock(_NOW), 100))
            wait_until_backend_waits_on_a_lock(engine, concurrent.pid)
        finally:
            pause.release.set()
        second_outcome = second.result(RESULT_TIMEOUT_SECONDS)
        with pytest.raises(InvalidAuditEventError, match="occurred_at"):
            first.result(RESULT_TIMEOUT_SECONDS)
    # Assert: only the second run's ids (100: result, 101: event, 102: result)
    assert [outcome.outcome for outcome in second_outcome] == [
        KeyOutcome.CREATED,
        KeyOutcome.CREATED,
    ]
    assert [result.result_id for result in _results(uow)] == [_id(100), _id(102)]
    assert [event.event_id for event in _events(uow)] == [_id(101)]


def test_rn23_rn33_lock_keys_are_distinct() -> None:
    # Assert: the ASCII bytes of RECONRUN and AUDITCHN
    assert int.from_bytes(b"RECONRUN", "big") == RECONCILIATION_RUN_LOCK_KEY
    assert int.from_bytes(b"AUDITCHN", "big") == AUDIT_CHAIN_LOCK_KEY
    assert RECONCILIATION_RUN_LOCK_KEY != AUDIT_CHAIN_LOCK_KEY


# ---------------------------------------------------------------- race on the results


_FIRST = make_stored_result(
    result_id=_id(500),
    key=_KEY,
    status=ReconciliationStatus.PENDENTE,
    discrepancies=(),
)
_OTHER_FIRST = make_stored_result(result_id=_id(501), key=_KEY, discrepancies=())


def _add_and_commit(uow: UnitOfWork, result: StoredReconciliationResult) -> None:
    with uow:
        uow.reconciliation_results.add(result)
        uow.commit()


@pytest.mark.parametrize(
    ("committed", "first", "second"),
    [
        pytest.param((), _FIRST, _OTHER_FIRST, id="two-first-results-of-a-key"),
        pytest.param(
            (_FIRST,),
            make_stored_result(result_id=_id(502), key=_KEY, previous_result_id=_id(500)),
            make_stored_result(result_id=_id(503), key=_KEY, previous_result_id=_id(500)),
            id="two-results-after-the-same-current",
        ),
    ],
)
def test_rn30_concurrent_results_of_a_key_raise_stale_instead_of_an_integrity_error(
    engine: Engine,
    uow: SqlAlchemyUnitOfWork,
    concurrent: ConcurrentUnitOfWork,
    committed: tuple[StoredReconciliationResult, ...],
    first: StoredReconciliationResult,
    second: StoredReconciliationResult,
) -> None:
    # Arrange
    for result in committed:
        _add_and_commit(uow, result)
    with ThreadPoolExecutor(max_workers=1) as executor:
        # Act: both read the same current result; the second insert waits for the first
        with uow:
            uow.reconciliation_results.add(first)
            pending = executor.submit(_add_and_commit, concurrent.uow, second)
            wait_until_backend_waits_on_a_lock(engine, concurrent.pid)
            uow.commit()
        # Assert
        with pytest.raises(StaleReconciliationResultError, match="ACQUIRER_A") as raised:
            pending.result(RESULT_TIMEOUT_SECONDS)
    assert isinstance(raised.value.__cause__, IntegrityError)
    assert _results(uow) == (*committed, first)


def test_rn30_concurrent_result_is_stored_when_the_first_transaction_rolls_back(
    engine: Engine, uow: SqlAlchemyUnitOfWork, concurrent: ConcurrentUnitOfWork
) -> None:
    # Arrange
    with ThreadPoolExecutor(max_workers=1) as executor:
        # Act: the first leaves without commit
        with uow:
            uow.reconciliation_results.add(_FIRST)
            pending = executor.submit(_add_and_commit, concurrent.uow, _OTHER_FIRST)
            wait_until_backend_waits_on_a_lock(engine, concurrent.pid)
        pending.result(RESULT_TIMEOUT_SECONDS)
    # Assert
    assert _results(uow) == (_OTHER_FIRST,)


@pytest.mark.parametrize(
    ("result", "constraint"),
    [
        pytest.param(
            make_stored_result(result_id=_id(500), key=MatchKey("ACQUIRER_B", "TX-1")),
            "uq_reconciliation_results_result_id",
            id="repeated-result-id",
        ),
        pytest.param(
            make_stored_result(result_id=_id(600), key=MatchKey("A" * 129, "TX-1")),
            "ck_reconciliation_results_source_max_length",
            id="source-too-long",
        ),
    ],
)
def test_rn30_other_integrity_errors_of_the_results_are_not_translated(
    uow: SqlAlchemyUnitOfWork, result: StoredReconciliationResult, constraint: str
) -> None:
    # Arrange
    _add_and_commit(uow, _FIRST)
    # Act / Assert
    with pytest.raises(IntegrityError, match=constraint):
        _add_and_commit(uow, result)
    assert _results(uow) == (_FIRST,)


def test_rn30_run_racing_a_writer_without_the_run_lock_rolls_back_as_stale(
    engine: Engine, uow: SqlAlchemyUnitOfWork, concurrent: ConcurrentUnitOfWork
) -> None:
    # Arrange: a writer that does not take the run lock holds a first result of TX-1
    _seed(uow)
    with ThreadPoolExecutor(max_workers=1) as executor:
        # Act
        with uow:
            uow.reconciliation_results.add(_FIRST)
            pending = executor.submit(_run(concurrent.uow, FakeClock(_NOW), 100))
            wait_until_backend_waits_on_a_lock(engine, concurrent.pid)
            uow.commit()
        # Assert: the whole run is undone, nothing of it is stored
        with pytest.raises(StaleReconciliationResultError):
            pending.result(RESULT_TIMEOUT_SECONDS)
    assert _results(uow) == (_FIRST,)
    assert _events(uow) == ()
