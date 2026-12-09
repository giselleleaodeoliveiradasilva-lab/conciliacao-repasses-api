"""Use case `RunReconciliation` with in-memory fakes (RN-13, RN-16, RN-23, RN-30, RN-31, RN-40).

The engine result of each key is compared with the current stored result of the key
(ADR-0015):

- no stored result: the engine result is stored as the first one; a finalized status also
  gets a ``TRANSICAO_AUTOMATICA`` event from no state, ``PENDENTE`` gets none;
- current ``PENDENTE`` and engine finalized: a new result pointing to it, plus the event;
- current ``PENDENTE`` and engine ``PENDENTE``: nothing is written;
- current finalized: nothing is written (RN-23, RN-30); if the engine now says otherwise,
  the key is flagged in the outcome.

Contract and records of the builders: fee 1.99% + 0.50, D+2, tolerance of 1 day. The entry
of 2026-03-10 with gross 100.00 expects net 97.51 (100.00 - 1.99 - 0.50) on 2026-03-12, in
the window [2026-03-11, 2026-03-13].
"""

from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest

from conciliacao.application.audit import AuditChainVerification, VerifyAuditChain
from conciliacao.application.reconciliation import KeyOutcome, ReconciledKey, RunReconciliation
from conciliacao.domain.audit import SYSTEM_AUTHOR, AuditEntityType, AuditEvent, AuditEventType
from conciliacao.domain.contract import Contract
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import (
    InvalidAuditEventError,
    InvalidReferenceDateError,
    StaleReconciliationResultError,
)
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus
from conciliacao.domain.stored_result import StoredReconciliationResult
from tests.builders import brl, make_contract, make_ledger_entry, make_settlement
from tests.fakes.clock import FakeClock
from tests.fakes.ids import SequentialIdGenerator
from tests.fakes.repositories import (
    InMemoryAuditEventRepository,
    InMemoryContractRepository,
    InMemoryLedgerEntryRepository,
    InMemoryReconciliationResultRepository,
    InMemoryReconciliationRunLock,
    InMemorySettlementRepository,
)
from tests.fakes.unit_of_work import FakeUnitOfWork

_NOW = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
_CORRELATION_ID = UUID("5f0c2b8e-1a7d-4c3e-9b6f-2d4e6a8c0b1d")
_LAST_DAY = date(2026, 3, 13)  # last day of the window of the default entry
_DAY_AFTER = date(2026, 3, 14)

_CONTRACT = make_contract()
_ENTRY = make_ledger_entry()
_SETTLEMENT = make_settlement()  # net 97.51 on 2026-03-12: CONCILIADO with _ENTRY
_KEY = MatchKey("ACQUIRER_A", "TX-1")

CONCILIADO = ReconciliationStatus.CONCILIADO
DIVERGENTE = ReconciliationStatus.DIVERGENTE
PENDENTE = ReconciliationStatus.PENDENTE
DUPLICADO = ReconciliationStatus.DUPLICADO


def _id(n: int) -> UUID:
    return UUID(int=n, version=4)


def _seed(
    uow: FakeUnitOfWork,
    *records: LedgerEntry | Settlement,
    contracts: tuple[Contract, ...] = (_CONTRACT,),
) -> None:
    with uow:
        for contract in contracts:
            uow.contracts.add(contract)
        for record in records:
            if isinstance(record, LedgerEntry):
                uow.ledger_entries.add(record)
            else:
                uow.settlements.add(record)
        uow.commit()


def _use_case(uow: FakeUnitOfWork, clock: FakeClock | None = None) -> RunReconciliation:
    return RunReconciliation(uow, clock or FakeClock(_NOW), SequentialIdGenerator())


def _results(uow: FakeUnitOfWork) -> tuple[StoredReconciliationResult, ...]:
    with uow:
        return uow.reconciliation_results.list_all()


def _events(uow: FakeUnitOfWork) -> tuple[AuditEvent, ...]:
    with uow:
        return uow.audit_events.list_all()


def _result(
    n: int,
    status: ReconciliationStatus,
    *,
    key: MatchKey = _KEY,
    discrepancies: tuple[DiscrepancyType, ...] = (),
    reference_date: date = _LAST_DAY,
    previous: int | None = None,
) -> StoredReconciliationResult:
    return StoredReconciliationResult(
        result_id=_id(n),
        key=key,
        status=status,
        discrepancies=discrepancies,
        reference_date=reference_date,
        previous_result_id=None if previous is None else _id(previous),
    )


def _transition(event: AuditEvent) -> tuple[object, ...]:
    """What the use case states about an event (the chain fields come from the ports)."""
    return (
        event.event_type,
        event.entity_type,
        event.entity_id,
        event.previous_state,
        event.new_state,
        event.reason,
        event.author,
        event.correlation_id,
    )


def _automatic(
    entity: int, previous: ReconciliationStatus | None, new: ReconciliationStatus
) -> tuple[object, ...]:
    return (
        AuditEventType.TRANSICAO_AUTOMATICA,
        AuditEntityType.RESULTADO_CONCILIACAO,
        _id(entity),
        previous,
        new,
        None,
        SYSTEM_AUTHOR,
        _CORRELATION_ID,
    )


# ---------------------------------------------------------------- first result of a key


def test_rn11_rn31_first_finalized_result_is_stored_with_an_automatic_transition() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, _ENTRY, _SETTLEMENT)
    # Act
    outcome = _use_case(uow).execute(_LAST_DAY, _CORRELATION_ID)
    # Assert: result id 1, then the event id 2 from the same generator
    assert outcome == (ReconciledKey(_KEY, CONCILIADO, KeyOutcome.CREATED),)
    assert _results(uow) == (_result(1, CONCILIADO),)
    (event,) = _events(uow)
    assert _transition(event) == _automatic(1, None, CONCILIADO)
    assert event.event_id == _id(2)
    assert event.occurred_at == _NOW


def test_rn13_first_pendente_result_is_stored_without_event() -> None:
    # Arrange: entry without settlement, on the last day of its window
    uow = FakeUnitOfWork()
    _seed(uow, _ENTRY)
    # Act
    outcome = _use_case(uow).execute(_LAST_DAY, _CORRELATION_ID)
    # Assert
    assert outcome == (ReconciledKey(_KEY, PENDENTE, KeyOutcome.CREATED),)
    assert _results(uow) == (_result(1, PENDENTE),)
    assert _events(uow) == ()


@pytest.mark.parametrize(
    ("records", "status", "discrepancies"),
    [
        pytest.param(
            (_ENTRY, make_settlement(net_amount=brl("90.00"))),
            DIVERGENTE,
            (DiscrepancyType.VALOR,),
            id="divergente",
        ),
        pytest.param(
            (_ENTRY, _SETTLEMENT, make_settlement(settlement_id="ST-2")),
            DUPLICADO,
            (DiscrepancyType.DUPLICIDADE,),
            id="duplicado",
        ),
        pytest.param((_ENTRY,), DIVERGENTE, (DiscrepancyType.ORFAO_INTERNO,), id="orphan-expired"),
    ],
)
def test_rn12_rn14_rn31_first_finalized_result_keeps_its_discrepancies_and_gets_an_event(
    records: tuple[LedgerEntry | Settlement, ...],
    status: ReconciliationStatus,
    discrepancies: tuple[DiscrepancyType, ...],
) -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, *records)
    # Act
    outcome = _use_case(uow).execute(_DAY_AFTER, _CORRELATION_ID)
    # Assert
    assert outcome == (ReconciledKey(_KEY, status, KeyOutcome.CREATED),)
    assert _results(uow) == (
        _result(1, status, discrepancies=discrepancies, reference_date=_DAY_AFTER),
    )
    assert [_transition(event) for event in _events(uow)] == [_automatic(1, None, status)]


def test_rn16_rn23_empty_data_stores_nothing_and_returns_no_key() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    # Act
    outcome = _use_case(uow).execute(_LAST_DAY, _CORRELATION_ID)
    # Assert
    assert outcome == ()
    assert _results(uow) == ()
    assert _events(uow) == ()


# ---------------------------------------------------------------- reprocessing (RN-23)

# One key of each status on 2026-03-13 (records inserted out of key order on purpose).
_MIXED: tuple[LedgerEntry | Settlement, ...] = (
    make_ledger_entry(transaction_id="TX-4"),
    make_settlement(transaction_id="TX-4", settlement_id="ST-4A"),
    make_settlement(transaction_id="TX-4", settlement_id="ST-4B"),
    make_ledger_entry(transaction_id="TX-3"),
    make_settlement(transaction_id="TX-3", settlement_id="ST-3", net_amount=brl("90.00")),
    make_ledger_entry(transaction_id="TX-2"),
    _ENTRY,
    _SETTLEMENT,
)
_MIXED_STATUSES = [
    (MatchKey("ACQUIRER_A", "TX-1"), CONCILIADO),
    (MatchKey("ACQUIRER_A", "TX-2"), PENDENTE),
    (MatchKey("ACQUIRER_A", "TX-3"), DIVERGENTE),
    (MatchKey("ACQUIRER_A", "TX-4"), DUPLICADO),
]


def test_rn16_rn31_keys_are_processed_and_returned_in_key_order() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, *_MIXED)
    # Act
    outcome = _use_case(uow).execute(_LAST_DAY, _CORRELATION_ID)
    # Assert: ids in key order; PENDENTE (TX-2, result 3) has no event
    assert outcome == tuple(
        ReconciledKey(key, status, KeyOutcome.CREATED) for key, status in _MIXED_STATUSES
    )
    assert [(result.key, result.result_id) for result in _results(uow)] == [
        (MatchKey("ACQUIRER_A", "TX-1"), _id(1)),
        (MatchKey("ACQUIRER_A", "TX-2"), _id(3)),
        (MatchKey("ACQUIRER_A", "TX-3"), _id(4)),
        (MatchKey("ACQUIRER_A", "TX-4"), _id(6)),
    ]
    assert [_transition(event) for event in _events(uow)] == [
        _automatic(1, None, CONCILIADO),
        _automatic(4, None, DIVERGENTE),
        _automatic(6, None, DUPLICADO),
    ]


def test_rn23_rerun_of_the_same_reference_date_without_new_data_writes_nothing() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, *_MIXED)
    use_case = _use_case(uow)
    use_case.execute(_LAST_DAY, _CORRELATION_ID)
    results, events = _results(uow), _events(uow)
    # Act
    outcome = use_case.execute(_LAST_DAY, UUID(int=7, version=4))
    # Assert
    assert outcome == tuple(
        ReconciledKey(key, status, KeyOutcome.UNCHANGED) for key, status in _MIXED_STATUSES
    )
    assert _results(uow) == results
    assert _events(uow) == events


def test_rn23_rn13_pendente_transitions_when_its_window_expires() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, _ENTRY)
    use_case = _use_case(uow)
    use_case.execute(_LAST_DAY, UUID(int=7, version=4))
    # Act: one day later, the window of the orphan entry has expired
    outcome = use_case.execute(_DAY_AFTER, _CORRELATION_ID)
    # Assert: result 2 points to result 1; the event is about the new result
    assert outcome == (ReconciledKey(_KEY, DIVERGENTE, KeyOutcome.TRANSITIONED),)
    assert _results(uow) == (
        _result(1, PENDENTE),
        _result(
            2,
            DIVERGENTE,
            discrepancies=(DiscrepancyType.ORFAO_INTERNO,),
            reference_date=_DAY_AFTER,
            previous=1,
        ),
    )
    assert [_transition(event) for event in _events(uow)] == [_automatic(2, PENDENTE, DIVERGENTE)]


def test_rn23_pendente_transitions_when_new_data_arrives() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, _ENTRY)
    use_case = _use_case(uow)
    use_case.execute(_LAST_DAY, UUID(int=7, version=4))
    _seed(uow, _SETTLEMENT, contracts=())
    # Act: same reference date, now with the settlement
    outcome = use_case.execute(_LAST_DAY, _CORRELATION_ID)
    # Assert
    assert outcome == (ReconciledKey(_KEY, CONCILIADO, KeyOutcome.TRANSITIONED),)
    assert _results(uow) == (_result(1, PENDENTE), _result(2, CONCILIADO, previous=1))
    assert [_transition(event) for event in _events(uow)] == [_automatic(2, PENDENTE, CONCILIADO)]


def test_rn23_pendente_that_stays_pendente_writes_nothing() -> None:
    # Arrange: first run on the expected date, second on the last day of the window
    uow = FakeUnitOfWork()
    _seed(uow, _ENTRY)
    use_case = _use_case(uow)
    use_case.execute(date(2026, 3, 12), _CORRELATION_ID)
    # Act
    outcome = use_case.execute(_LAST_DAY, _CORRELATION_ID)
    # Assert: the stored result keeps the reference date of the first run
    assert outcome == (ReconciledKey(_KEY, PENDENTE, KeyOutcome.UNCHANGED),)
    assert _results(uow) == (_result(1, PENDENTE, reference_date=date(2026, 3, 12)),)
    assert _events(uow) == ()


def test_rn06_rn23_pendente_without_contract_transitions_once_the_contract_exists() -> None:
    # Arrange: pair without contract is PENDENTE (RN-06)
    uow = FakeUnitOfWork()
    _seed(uow, _ENTRY, _SETTLEMENT, contracts=())
    use_case = _use_case(uow)
    use_case.execute(_LAST_DAY, _CORRELATION_ID)
    _seed(uow, contracts=(_CONTRACT,))
    # Act
    outcome = use_case.execute(_LAST_DAY, _CORRELATION_ID)
    # Assert
    assert outcome == (ReconciledKey(_KEY, CONCILIADO, KeyOutcome.TRANSITIONED),)
    assert [_transition(event) for event in _events(uow)] == [_automatic(2, PENDENTE, CONCILIADO)]


def test_rn14_rn23_rn30_pendente_transitions_to_duplicado_when_two_settlements_arrive() -> None:
    # Arrange: orphan entry is PENDENTE; then two settlements of the same key arrive
    uow = FakeUnitOfWork()
    _seed(uow, _ENTRY)
    use_case = _use_case(uow)
    use_case.execute(_LAST_DAY, UUID(int=7, version=4))
    _seed(uow, _SETTLEMENT, make_settlement(settlement_id="ST-2"), contracts=())
    # Act
    outcome = use_case.execute(_LAST_DAY, _CORRELATION_ID)
    # Assert
    assert outcome == (ReconciledKey(_KEY, DUPLICADO, KeyOutcome.TRANSITIONED),)
    assert _results(uow) == (
        _result(1, PENDENTE),
        _result(2, DUPLICADO, discrepancies=(DiscrepancyType.DUPLICIDADE,), previous=1),
    )
    assert [_transition(event) for event in _events(uow)] == [_automatic(2, PENDENTE, DUPLICADO)]


# ---------------------------------------------------------------- finalized results (RN-30)


@pytest.mark.parametrize(
    ("first", "later", "stored"),
    [
        pytest.param(
            (_ENTRY, _SETTLEMENT),
            (make_settlement(settlement_id="ST-2"),),
            _result(1, CONCILIADO, reference_date=_DAY_AFTER),
            id="conciliado-now-duplicado",
        ),
        pytest.param(
            (_ENTRY,),
            (make_settlement(net_amount=brl("90.00")),),
            _result(
                1,
                DIVERGENTE,
                discrepancies=(DiscrepancyType.ORFAO_INTERNO,),
                reference_date=_DAY_AFTER,
            ),
            id="same-status-other-discrepancies",
        ),
    ],
)
def test_rn23_rn30_finalized_result_is_kept_and_flagged_when_the_engine_now_differs(
    first: tuple[LedgerEntry | Settlement, ...],
    later: tuple[Settlement, ...],
    stored: StoredReconciliationResult,
) -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, *first)
    use_case = _use_case(uow)
    use_case.execute(_DAY_AFTER, _CORRELATION_ID)
    events = _events(uow)
    _seed(uow, *later, contracts=())
    # Act
    outcome = use_case.execute(_DAY_AFTER, _CORRELATION_ID)
    # Assert: the vigente status is reported; nothing is written
    assert outcome == (
        ReconciledKey(_KEY, stored.status, KeyOutcome.FINALIZED_DIFFERS_FROM_ENGINE),
    )
    assert _results(uow) == (stored,)
    assert _events(uow) == events


def test_rn13_rn30_finalized_result_is_kept_when_an_earlier_date_makes_the_engine_pendente() -> (
    None
):
    # Arrange: orphan entry finalized as DIVERGENTE once its window expired
    uow = FakeUnitOfWork()
    _seed(uow, _ENTRY)
    use_case = _use_case(uow)
    use_case.execute(_DAY_AFTER, _CORRELATION_ID)
    events = _events(uow)
    # Act: on the last day of the window the engine says PENDENTE
    outcome = use_case.execute(_LAST_DAY, UUID(int=7, version=4))
    # Assert: the vigente status is reported; nothing is written
    assert outcome == (ReconciledKey(_KEY, DIVERGENTE, KeyOutcome.FINALIZED_DIFFERS_FROM_ENGINE),)
    assert _results(uow) == (
        _result(
            1,
            DIVERGENTE,
            discrepancies=(DiscrepancyType.ORFAO_INTERNO,),
            reference_date=_DAY_AFTER,
        ),
    )
    assert _events(uow) == events
    assert len(events) == 1


def test_rn23_rn30_finalized_result_equal_to_the_engine_on_a_later_date_is_unchanged() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, _ENTRY, _SETTLEMENT)
    use_case = _use_case(uow)
    use_case.execute(_LAST_DAY, _CORRELATION_ID)
    # Act
    outcome = use_case.execute(date(2026, 12, 31), _CORRELATION_ID)
    # Assert
    assert outcome == (ReconciledKey(_KEY, CONCILIADO, KeyOutcome.UNCHANGED),)
    assert _results(uow) == (_result(1, CONCILIADO),)
    assert len(_events(uow)) == 1


def test_rn33_events_of_several_runs_form_an_intact_chain() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, *_MIXED)
    use_case = _use_case(uow)
    use_case.execute(_LAST_DAY, _CORRELATION_ID)
    # Act: TX-2 transitions on the next day
    use_case.execute(_DAY_AFTER, _CORRELATION_ID)
    # Assert
    assert len(_events(uow)) == 4
    assert VerifyAuditChain(uow).execute() == AuditChainVerification(
        intact=True, event_id=None, position=None, issue=None
    )


# ---------------------------------------------------------------- reference date (RN-40)


@pytest.mark.parametrize(
    "reference_date",
    [
        pytest.param(datetime(2026, 3, 13, tzinfo=UTC), id="datetime"),
        pytest.param("2026-03-13", id="str"),
        pytest.param(None, id="none"),
    ],
)
def test_rn40_reference_date_that_is_not_a_plain_date_is_rejected(reference_date: object) -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, _ENTRY, _SETTLEMENT)
    # Act / Assert
    with pytest.raises(InvalidReferenceDateError, match="reference_date"):
        _use_case(uow).execute(reference_date, _CORRELATION_ID)  # type: ignore[arg-type]
    assert _results(uow) == ()


# ---------------------------------------------------------------- transaction


class _SpyUnitOfWork(FakeUnitOfWork):
    """Records, in order, the run lock, the repositories used and the commits."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []

    @property
    def ledger_entries(self) -> InMemoryLedgerEntryRepository:
        self.calls.append("ledger_entries")
        return super().ledger_entries

    @property
    def settlements(self) -> InMemorySettlementRepository:
        self.calls.append("settlements")
        return super().settlements

    @property
    def contracts(self) -> InMemoryContractRepository:
        self.calls.append("contracts")
        return super().contracts

    @property
    def reconciliation_results(self) -> InMemoryReconciliationResultRepository:
        self.calls.append("reconciliation_results")
        return super().reconciliation_results

    @property
    def audit_events(self) -> InMemoryAuditEventRepository:
        self.calls.append("audit_events")
        return super().audit_events

    def _new_reconciliation_run_lock(self) -> InMemoryReconciliationRunLock:
        calls = self.calls

        class _Lock(InMemoryReconciliationRunLock):
            def acquire(self) -> None:
                super().acquire()
                calls.append("run_lock")

        return _Lock()

    def commit(self) -> None:
        self.calls.append("commit")
        super().commit()


def test_rn23_run_lock_is_taken_before_any_read_and_there_is_a_single_commit() -> None:
    # Arrange
    uow = _SpyUnitOfWork()
    _seed(uow, *_MIXED)
    uow.calls.clear()
    # Act
    _use_case(uow).execute(_LAST_DAY, _CORRELATION_ID)
    # Assert
    assert uow.calls[0] == "run_lock"
    assert uow.calls.count("run_lock") == 1
    assert uow.calls.count("commit") == 1
    assert uow.calls[-1] == "commit"


def test_rn31_invalid_event_rolls_back_every_result_of_the_run() -> None:
    # Arrange: a naive instant from the clock makes the first event invalid (RN-40)
    uow = FakeUnitOfWork()
    _seed(uow, *_MIXED)
    use_case = _use_case(uow, FakeClock(datetime(2026, 11, 30, 12, 0)))  # noqa: DTZ001
    # Act / Assert
    with pytest.raises(InvalidAuditEventError, match="occurred_at"):
        use_case.execute(_LAST_DAY, _CORRELATION_ID)
    assert _results(uow) == ()
    assert _events(uow) == ()


class _StaleOnSecondKeyUnitOfWork(FakeUnitOfWork):
    """Results repository that fails the second `add`, as a concurrent writer would."""

    def _new_reconciliation_result_repository(
        self, records: list[StoredReconciliationResult]
    ) -> InMemoryReconciliationResultRepository:
        class _Racing(InMemoryReconciliationResultRepository):
            def add(self, result: StoredReconciliationResult) -> None:
                if self.records:
                    raise StaleReconciliationResultError("concurrent result")
                super().add(result)

        return _Racing(records)


def test_rn30_stale_result_rolls_back_the_whole_run() -> None:
    # Arrange
    uow = _StaleOnSecondKeyUnitOfWork()
    _seed(uow, *_MIXED)
    # Act / Assert: TX-1 (result and event) was written before TX-2 failed
    with pytest.raises(StaleReconciliationResultError):
        _use_case(uow).execute(_LAST_DAY, _CORRELATION_ID)
    assert _results(uow) == ()
    assert _events(uow) == ()


def test_rn13_rn17_key_with_expected_date_out_of_range_is_stored_as_pendente_alone() -> None:
    # Arrange: D+2 from 9999-12-31 is out of the supported date range (stored before the
    # RN-41 ceilings); TX-1 is an ordinary CONCILIADO pair
    uow = FakeUnitOfWork()
    out_of_range = make_ledger_entry(transaction_id="TX-0", transaction_date=date(9999, 12, 31))
    _seed(uow, out_of_range, _ENTRY, _SETTLEMENT)
    # Act
    outcome = _use_case(uow).execute(_LAST_DAY, _CORRELATION_ID)
    # Assert: the run goes on; that key is PENDENTE without discrepancies and has no event
    assert outcome == (
        ReconciledKey(MatchKey("ACQUIRER_A", "TX-0"), PENDENTE, KeyOutcome.CREATED),
        ReconciledKey(_KEY, CONCILIADO, KeyOutcome.CREATED),
    )
    assert _results(uow) == (
        _result(1, PENDENTE, key=MatchKey("ACQUIRER_A", "TX-0")),
        _result(2, CONCILIADO),
    )
    assert [_transition(event) for event in _events(uow)] == [_automatic(2, None, CONCILIADO)]


def test_rn16_clock_advances_only_per_event() -> None:
    # Arrange: each event takes the next instant; PENDENTE takes none
    uow = FakeUnitOfWork()
    _seed(uow, *_MIXED)
    clock = FakeClock(_NOW, step=timedelta(seconds=1))
    # Act
    _use_case(uow, clock).execute(_LAST_DAY, _CORRELATION_ID)
    # Assert
    assert [event.occurred_at for event in _events(uow)] == [
        _NOW,
        _NOW + timedelta(seconds=1),
        _NOW + timedelta(seconds=2),
    ]
