"""Manual actions on PostgreSQL 17 (RN-14, RN-23, RN-30 to RN-33; ADR-0017).

- End to end: each action stores a new result pointing to the original and its manual event,
  in one transaction; the chain stays intact (`VerifyAuditChain`).
- Concurrency: a manual action takes the run lock (``RECONRUN``) before reading, so it waits
  for a reconciliation run in progress; two actions on the same result are serialized the
  same way, and the second one finds the result no longer current
  (`StaleReconciliationResultError`).
- Reversal and the next run (RN-23): the ``PENDENTE`` opened by a reversal is reclassified
  with the current data.

These tests commit for real; the `engine` fixture empties the tables at the end.

Seed, run at 2026-03-13 with ids from 1 (contract of the builders: 1.99% + 0.50, D+2, 1 day):
TX-1 pair -> ``CONCILIADO`` (result 1, event 2); TX-2 pair with net 90.00 instead of 97.51
-> ``DIVERGENTE`` with ``VALOR`` (result 3, event 4); TX-3 with two settlements ->
``DUPLICADO`` (result 5, event 6); TX-4 entry only -> ``PENDENTE`` until 2026-03-13 (result 7,
no event).
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.application.audit import AuditChainVerification, VerifyAuditChain
from conciliacao.application.manual_actions import AdjustResult, ResolveDuplicate, ReverseResult
from conciliacao.application.ports import Clock, UnitOfWork
from conciliacao.application.reconciliation import KeyOutcome, ReconciledKey, RunReconciliation
from conciliacao.domain.audit import AuditEntityType, AuditEvent, AuditEventType
from conciliacao.domain.errors import (
    InvalidTransitionError,
    ReconciliationResultNotFoundError,
    StaleReconciliationResultError,
)
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus
from conciliacao.domain.stored_result import StoredReconciliationResult
from conciliacao.infrastructure.db.repositories import RECONCILIATION_RUN_LOCK_KEY
from conciliacao.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWork
from tests.builders import brl, make_contract, make_ledger_entry, make_settlement
from tests.fakes.clock import FakeClock
from tests.fakes.ids import SequentialIdGenerator
from tests.integration.concurrency import (
    RESULT_TIMEOUT_SECONDS,
    ConcurrentUnitOfWork,
    Pause,
    wait_until_backend_waits_on_a_lock,
)

pytestmark = pytest.mark.integration

_NOW = datetime(2026, 12, 1, 9, 30, 0, tzinfo=UTC)
_LAST_DAY = date(2026, 3, 13)
_DAY_AFTER = date(2026, 3, 14)
_CORRELATION_ID = UUID(int=900, version=4)
_AUTHOR = "ana.souza"
_REASON = "Correção após conferência — operação nº 42"
_INTACT = AuditChainVerification(intact=True, event_id=None, position=None, issue=None)

CONCILIADO = ReconciliationStatus.CONCILIADO
DIVERGENTE = ReconciliationStatus.DIVERGENTE
PENDENTE = ReconciliationStatus.PENDENTE
DUPLICADO = ReconciliationStatus.DUPLICADO


def _id(n: int) -> UUID:
    return UUID(int=n, version=4)


def _key(transaction_id: str) -> MatchKey:
    return MatchKey("ACQUIRER_A", transaction_id)


@pytest.fixture
def uow(session_factory: sessionmaker[Session]) -> SqlAlchemyUnitOfWork:
    return SqlAlchemyUnitOfWork(session_factory)


def _seed_and_run(uow: UnitOfWork) -> None:
    with uow:
        uow.contracts.add(make_contract())
        for transaction_id in ("TX-1", "TX-2", "TX-3", "TX-4"):
            uow.ledger_entries.add(make_ledger_entry(transaction_id=transaction_id))
        uow.settlements.add(make_settlement(transaction_id="TX-1", settlement_id="ST-1"))
        uow.settlements.add(
            make_settlement(transaction_id="TX-2", settlement_id="ST-2", net_amount=brl("90.00"))
        )
        uow.settlements.add(make_settlement(transaction_id="TX-3", settlement_id="ST-3A"))
        uow.settlements.add(make_settlement(transaction_id="TX-3", settlement_id="ST-3B"))
        uow.commit()
    RunReconciliation(uow, FakeClock(_NOW), SequentialIdGenerator(1)).execute(
        _LAST_DAY, _CORRELATION_ID
    )


def _results(uow: UnitOfWork) -> tuple[StoredReconciliationResult, ...]:
    with uow:
        return uow.reconciliation_results.list_all()


def _events(uow: UnitOfWork) -> tuple[AuditEvent, ...]:
    with uow:
        return uow.audit_events.list_all()


def _adjust(uow: UnitOfWork, clock: Clock, first_id: int, result_id: UUID) -> Callable[[], object]:
    use_case = AdjustResult(uow, clock, SequentialIdGenerator(first_id))
    return lambda: use_case.execute(
        result_id, reason=_REASON, author=_AUTHOR, correlation_id=_CORRELATION_ID
    )


def _resolve(uow: UnitOfWork, clock: Clock, first_id: int, result_id: UUID) -> Callable[[], object]:
    use_case = ResolveDuplicate(uow, clock, SequentialIdGenerator(first_id))
    return lambda: use_case.execute(
        result_id,
        new_status=DIVERGENTE,
        discrepancies=(DiscrepancyType.PRAZO, DiscrepancyType.VALOR),
        reason=_REASON,
        author=_AUTHOR,
        correlation_id=_CORRELATION_ID,
    )


def _reverse(uow: UnitOfWork, clock: Clock, first_id: int, result_id: UUID) -> Callable[[], object]:
    use_case = ReverseResult(uow, clock, SequentialIdGenerator(first_id))
    return lambda: use_case.execute(
        result_id, reason=_REASON, author=_AUTHOR, correlation_id=_CORRELATION_ID
    )


# ---------------------------------------------------------------- end to end


@pytest.mark.parametrize(
    ("action", "original", "expected", "event_type", "previous_state"),
    [
        pytest.param(
            _adjust,
            3,
            StoredReconciliationResult(_id(100), _key("TX-2"), CONCILIADO, (), _LAST_DAY, _id(3)),
            AuditEventType.AJUSTE,
            DIVERGENTE,
            id="adjustment",
        ),
        pytest.param(
            _resolve,
            5,
            StoredReconciliationResult(
                _id(100),
                _key("TX-3"),
                DIVERGENTE,
                (DiscrepancyType.VALOR, DiscrepancyType.PRAZO),
                _LAST_DAY,
                _id(5),
            ),
            AuditEventType.RESOLUCAO,
            DUPLICADO,
            id="resolution",
        ),
        pytest.param(
            _reverse,
            1,
            StoredReconciliationResult(_id(100), _key("TX-1"), PENDENTE, (), _LAST_DAY, _id(1)),
            AuditEventType.ESTORNO,
            CONCILIADO,
            id="reversal",
        ),
    ],
)
def test_rn30_rn31_rn33_manual_action_is_stored_with_its_event_and_the_chain_stays_intact(
    uow: SqlAlchemyUnitOfWork,
    action: Callable[[UnitOfWork, Clock, int, UUID], Callable[[], object]],
    original: int,
    expected: StoredReconciliationResult,
    event_type: AuditEventType,
    previous_state: ReconciliationStatus,
) -> None:
    # Arrange
    _seed_and_run(uow)
    before = _results(uow)
    # Act
    new = action(uow, FakeClock(_NOW), 100, _id(original))()
    # Assert: the original rows are kept as they were; one new result and one new event,
    # read back from the database with the non-ASCII reason intact
    assert new == expected
    assert _results(uow) == (*before, expected)
    last = _events(uow)[-1]
    assert (
        last.event_id,
        last.event_type,
        last.entity_type,
        last.entity_id,
        last.previous_state,
        last.new_state,
        last.reason,
        last.author,
        last.correlation_id,
    ) == (
        _id(101),
        event_type,
        AuditEntityType.RESULTADO_CONCILIACAO,
        _id(100),
        previous_state,
        expected.status,
        "Correção após conferência — operação nº 42",
        _AUTHOR,
        _CORRELATION_ID,
    )
    assert len(_events(uow)) == 4
    assert VerifyAuditChain(uow).execute() == _INTACT


@pytest.mark.parametrize(
    ("result_id", "error"),
    [
        pytest.param(_id(77), ReconciliationResultNotFoundError, id="unknown"),
        pytest.param(_id(1), InvalidTransitionError, id="adjust-conciliado"),
    ],
)
def test_rn30_failed_manual_action_writes_nothing_on_postgresql(
    uow: SqlAlchemyUnitOfWork, result_id: UUID, error: type[Exception]
) -> None:
    # Arrange
    _seed_and_run(uow)
    before = (_results(uow), _events(uow))
    # Act / Assert
    with pytest.raises(error):
        _adjust(uow, FakeClock(_NOW), 100, result_id)()
    assert (_results(uow), _events(uow)) == before


def test_rn30_older_result_of_the_key_raises_stale_on_postgresql(
    uow: SqlAlchemyUnitOfWork,
) -> None:
    # Arrange: TX-1 CONCILIADO (1) reversed into PENDENTE (100)
    _seed_and_run(uow)
    _reverse(uow, FakeClock(_NOW), 100, _id(1))()
    # Act / Assert: result 1 is no longer current
    with pytest.raises(StaleReconciliationResultError, match=str(_id(1))):
        _reverse(uow, FakeClock(_NOW), 200, _id(1))()
    assert [result.result_id for result in _results(uow)][-1] == _id(100)


# ---------------------------------------------------------------- concurrency


class _PausingClock:
    """`Clock` that pauses on its first call (inside `AppendAuditEvent`, both locks held)."""

    def __init__(self, pause: Pause) -> None:
        self._pause = pause

    def now(self) -> datetime:
        self._pause()
        return _NOW


def _waited_advisory_keys(engine: Engine, pid: int) -> list[int]:
    """Keys of the advisory locks the backend `pid` is waiting for (64-bit form)."""
    query = text(
        "SELECT (classid::bigint << 32) | objid::bigint FROM pg_locks "
        "WHERE pid = :pid AND locktype = 'advisory' AND NOT granted"
    )
    with engine.connect() as conn:
        return [int(key) for key in conn.execute(query, {"pid": pid}).scalars()]


def test_rn23_rn30_manual_action_waits_for_a_run_in_progress_on_the_run_lock(
    engine: Engine, uow: SqlAlchemyUnitOfWork, concurrent: ConcurrentUnitOfWork
) -> None:
    # Arrange: the run of the day after finalizes TX-4 (result 50, event 51) and pauses
    _seed_and_run(uow)
    pause = Pause()
    run = RunReconciliation(uow, _PausingClock(pause), SequentialIdGenerator(50))
    with ThreadPoolExecutor(max_workers=2) as executor:
        try:
            # Act: the reversal of TX-1 (result 100, event 101) starts while the run holds
            # the run lock and the chain lock, uncommitted
            running = executor.submit(run.execute, _DAY_AFTER, _CORRELATION_ID)
            pause.wait_until_reached()
            action = executor.submit(_reverse(concurrent.uow, FakeClock(_NOW), 100, _id(1)))
            wait_until_backend_waits_on_a_lock(engine, concurrent.pid)
            waited = _waited_advisory_keys(engine, concurrent.pid)
        finally:
            pause.release.set()
        outcome = running.result(RESULT_TIMEOUT_SECONDS)
        reversed_result = action.result(RESULT_TIMEOUT_SECONDS)
    # Assert: the action waited on RECONRUN (taken before any read), then ran after the run
    assert waited == [RECONCILIATION_RUN_LOCK_KEY]
    assert outcome[3] == ReconciledKey(_key("TX-4"), DIVERGENTE, KeyOutcome.TRANSITIONED)
    assert reversed_result == StoredReconciliationResult(
        _id(100), _key("TX-1"), PENDENTE, (), _LAST_DAY, _id(1)
    )
    assert [event.event_id for event in _events(uow)][-2:] == [_id(51), _id(101)]
    assert VerifyAuditChain(uow).execute() == _INTACT


def test_rn30_second_concurrent_action_on_the_same_result_raises_stale(
    engine: Engine, uow: SqlAlchemyUnitOfWork, concurrent: ConcurrentUnitOfWork
) -> None:
    # Arrange
    _seed_and_run(uow)
    pause = Pause()
    with ThreadPoolExecutor(max_workers=2) as executor:
        try:
            # Act: the first adjustment of TX-2 (result 100, event 101) pauses holding both
            # locks; the second one (ids from 200) waits on the run lock
            first = executor.submit(_adjust(uow, _PausingClock(pause), 100, _id(3)))
            pause.wait_until_reached()
            second = executor.submit(_adjust(concurrent.uow, FakeClock(_NOW), 200, _id(3)))
            wait_until_backend_waits_on_a_lock(engine, concurrent.pid)
            waited = _waited_advisory_keys(engine, concurrent.pid)
        finally:
            pause.release.set()
        first_result = first.result(RESULT_TIMEOUT_SECONDS)
        # Assert: after the first commits, result 3 is no longer current
        with pytest.raises(StaleReconciliationResultError, match=str(_id(3))):
            second.result(RESULT_TIMEOUT_SECONDS)
    assert waited == [RECONCILIATION_RUN_LOCK_KEY]
    assert first_result == StoredReconciliationResult(
        _id(100), _key("TX-2"), CONCILIADO, (), _LAST_DAY, _id(3)
    )
    assert [result.result_id for result in _results(uow)][-1] == _id(100)
    assert [event.event_type for event in _events(uow)].count(AuditEventType.AJUSTE) == 1
    assert VerifyAuditChain(uow).execute() == _INTACT


# ---------------------------------------------------------------- reversal and the next run


def test_rn23_rn30_reversal_reopens_the_key_and_the_next_run_reclassifies_it_with_new_data(
    uow: SqlAlchemyUnitOfWork,
) -> None:
    # Arrange: TX-1 CONCILIADO (result 1); a second settlement of TX-1 arrives
    _seed_and_run(uow)
    with uow:
        uow.settlements.add(make_settlement(transaction_id="TX-1", settlement_id="ST-1B"))
        uow.commit()
    flagged = RunReconciliation(uow, FakeClock(_NOW), SequentialIdGenerator(30)).execute(
        _LAST_DAY, _CORRELATION_ID
    )
    # Act: reverse (result 100, event 101); run (result 40, event 41); resolve (300, 301)
    _reverse(uow, FakeClock(_NOW), 100, _id(1))()
    rerun = RunReconciliation(uow, FakeClock(_NOW), SequentialIdGenerator(40)).execute(
        _LAST_DAY, _CORRELATION_ID
    )
    resolved = ResolveDuplicate(uow, FakeClock(_NOW), SequentialIdGenerator(300)).execute(
        _id(40),
        new_status=CONCILIADO,
        reason="ST-1B é reenvio de ST-1",
        author=_AUTHOR,
        correlation_id=_CORRELATION_ID,
    )
    # Assert
    assert flagged[0] == ReconciledKey(
        _key("TX-1"), CONCILIADO, KeyOutcome.FINALIZED_DIFFERS_FROM_ENGINE
    )
    assert rerun[0] == ReconciledKey(_key("TX-1"), DUPLICADO, KeyOutcome.TRANSITIONED)
    assert resolved == StoredReconciliationResult(
        _id(300), _key("TX-1"), CONCILIADO, (), _LAST_DAY, _id(40)
    )
    # The seed run stored 1, 3, 5 and 7; the flagged run stored nothing
    assert [
        (result.result_id, result.key, result.status, result.previous_result_id)
        for result in _results(uow)
    ][4:] == [
        (_id(100), _key("TX-1"), PENDENTE, _id(1)),
        (_id(40), _key("TX-1"), DUPLICADO, _id(100)),
        (_id(300), _key("TX-1"), CONCILIADO, _id(40)),
    ]
    assert [
        (event.event_type, event.entity_id, event.previous_state, event.new_state)
        for event in _events(uow)
    ][-3:] == [
        (AuditEventType.ESTORNO, _id(100), CONCILIADO, PENDENTE),
        (AuditEventType.TRANSICAO_AUTOMATICA, _id(40), PENDENTE, DUPLICADO),
        (AuditEventType.RESOLUCAO, _id(300), DUPLICADO, CONCILIADO),
    ]
    assert VerifyAuditChain(uow).execute() == _INTACT


def test_rn23_rn30_reversal_without_new_data_goes_back_to_the_same_status_on_postgresql(
    uow: SqlAlchemyUnitOfWork,
) -> None:
    # Arrange: TX-1 CONCILIADO (result 1) reversed into PENDENTE (result 100)
    _seed_and_run(uow)
    _reverse(uow, FakeClock(_NOW), 100, _id(1))()
    # Act: same data and reference date (result 40, event 41)
    outcome = RunReconciliation(uow, FakeClock(_NOW), SequentialIdGenerator(40)).execute(
        _LAST_DAY, _CORRELATION_ID
    )
    # Assert: only TX-1 changes; the other keys are unchanged
    assert [key.outcome for key in outcome] == [
        KeyOutcome.TRANSITIONED,
        KeyOutcome.UNCHANGED,
        KeyOutcome.UNCHANGED,
        KeyOutcome.UNCHANGED,
    ]
    assert outcome[0] == ReconciledKey(_key("TX-1"), CONCILIADO, KeyOutcome.TRANSITIONED)
    newest = _results(uow)[-1]
    assert (newest.result_id, newest.status, newest.previous_result_id) == (
        _id(40),
        CONCILIADO,
        _id(100),
    )
    assert VerifyAuditChain(uow).execute() == _INTACT
