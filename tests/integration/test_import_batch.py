"""`ImportBatch` with the SQLAlchemy unit of work on a real PostgreSQL 17 (RN-20, RN-21).

Covers what only a real database shows: atomic rejection of a batch with a conflicting
record (batch row included), two concurrent imports of the same batch (the second waits and
returns "already existing", without a database error) and two concurrent batches with
overlapping keys given in opposite order (no deadlock, thanks to the key-ordered writes).

These tests commit for real; the `engine` fixture truncates every table at the end.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from types import TracebackType
from typing import Self

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.application.import_batch import ImportBatch, ImportBatchResult
from conciliacao.application.ports import (
    AuditEventRepository,
    BatchRepository,
    ContractRepository,
    IdempotencyKeyRepository,
    LedgerEntryRepository,
    ReconciliationResultRepository,
    ReconciliationRunLock,
    SettlementRepository,
    UnitOfWork,
)
from conciliacao.domain.batch import Batch
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import ConflictingRecordError
from conciliacao.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWork
from tests.builders import brl, make_ledger_entry, make_parsed_batch, make_settlement
from tests.integration.concurrency import (
    RESULT_TIMEOUT_SECONDS,
    ConcurrentUnitOfWork,
    Pause,
    wait_until_backend_waits_on_a_lock,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def uow(session_factory: sessionmaker[Session]) -> SqlAlchemyUnitOfWork:
    return SqlAlchemyUnitOfWork(session_factory)


def _stored_ledger_entries(uow: UnitOfWork) -> tuple[LedgerEntry, ...]:
    with uow:
        return uow.ledger_entries.list_all()


def _stored_settlements(uow: UnitOfWork) -> tuple[Settlement, ...]:
    with uow:
        return uow.settlements.list_all()


def _stored_batch(uow: UnitOfWork, content_hash: str) -> Batch | None:
    with uow:
        return uow.batches.find_by_hash(content_hash)


# ---------------------------------------------------------------- sequential


def test_rn20_new_ledger_entries_batch_is_stored_in_key_order(uow: SqlAlchemyUnitOfWork) -> None:
    # Arrange
    tx_2, tx_1 = make_ledger_entry(transaction_id="TX-2"), make_ledger_entry(transaction_id="TX-1")
    parsed = make_parsed_batch(tx_2, tx_1)
    # Act
    result = ImportBatch(uow).execute(parsed)
    # Assert: read in insertion (PK) order, which is the write order
    assert result == ImportBatchResult(batch=parsed.batch, created=True)
    assert _stored_batch(uow, parsed.content_hash) == parsed.batch
    assert _stored_ledger_entries(uow) == (tx_1, tx_2)


def test_rn20_new_settlements_batch_is_stored_in_key_order(uow: SqlAlchemyUnitOfWork) -> None:
    # Arrange
    st_2 = make_settlement(settlement_id="ST-2", transaction_id="TX-1")
    st_1 = make_settlement(settlement_id="ST-1", transaction_id="TX-2", gross_amount=brl("100.00"))
    parsed = make_parsed_batch(st_2, st_1)
    # Act
    result = ImportBatch(uow).execute(parsed)
    # Assert
    assert result == ImportBatchResult(batch=parsed.batch, created=True)
    assert _stored_batch(uow, parsed.content_hash) == parsed.batch
    assert _stored_settlements(uow) == (st_1, st_2)


def test_rn20_reimport_returns_the_existing_batch_and_writes_nothing(
    uow: SqlAlchemyUnitOfWork,
) -> None:
    # Arrange: same hash, another record; only "nothing is written" keeps it out
    first = make_parsed_batch(make_ledger_entry(transaction_id="TX-1"))
    ImportBatch(uow).execute(first)
    same_hash = make_parsed_batch(
        make_ledger_entry(transaction_id="TX-2"), content_hash=first.content_hash
    )
    # Act
    result = ImportBatch(uow).execute(same_hash)
    # Assert
    assert result == ImportBatchResult(batch=first.batch, created=False)
    assert _stored_ledger_entries(uow) == (make_ledger_entry(transaction_id="TX-1"),)


def test_rn21_conflict_in_the_middle_of_the_batch_writes_nothing_not_even_the_batch(
    uow: SqlAlchemyUnitOfWork,
) -> None:
    # Arrange
    stored = make_ledger_entry(transaction_id="TX-2")
    with uow:
        uow.ledger_entries.add(stored)
        uow.commit()
    parsed = make_parsed_batch(
        make_ledger_entry(transaction_id="TX-1"),
        make_ledger_entry(transaction_id="TX-2", gross_amount=brl("1.00")),
        make_ledger_entry(transaction_id="TX-3"),
    )
    # Act
    with pytest.raises(ConflictingRecordError, match="TX-2"):
        ImportBatch(uow).execute(parsed)
    # Assert
    assert _stored_ledger_entries(uow) == (stored,)
    assert _stored_batch(uow, parsed.content_hash) is None


# ---------------------------------------------------------------- concurrent


class _PausingLedgerEntryRepository:
    """Pauses right after the first ledger entry is written (its row lock is held)."""

    def __init__(self, inner: LedgerEntryRepository, pause: Pause | None) -> None:
        self._inner = inner
        self._pause = pause

    def add(self, entry: LedgerEntry) -> None:
        self._inner.add(entry)
        if self._pause is not None:
            pause, self._pause = self._pause, None
            pause()

    def list_all(self) -> tuple[LedgerEntry, ...]:
        return self._inner.list_all()


class _FirstImportFailedError(Exception):
    """Makes the paused first import leave its unit of work without committing."""


class _PausingUnitOfWork:
    """`SqlAlchemyUnitOfWork` that pauses after the first ledger entry or before commit.

    With `fail_before_commit`, the commit is replaced by `_FirstImportFailedError` once the
    pause is released, so the transaction rolls back after having written everything.
    """

    def __init__(
        self,
        inner: SqlAlchemyUnitOfWork,
        *,
        after_first_ledger_entry: Pause | None = None,
        before_commit: Pause | None = None,
        fail_before_commit: bool = False,
    ) -> None:
        self._inner = inner
        self._fail_before_commit = fail_before_commit
        self._before_commit = before_commit
        self._after_first_ledger_entry = after_first_ledger_entry
        self._ledger_entries: _PausingLedgerEntryRepository | None = None

    @property
    def ledger_entries(self) -> LedgerEntryRepository:
        assert self._ledger_entries is not None
        return self._ledger_entries

    @property
    def settlements(self) -> SettlementRepository:
        return self._inner.settlements

    @property
    def contracts(self) -> ContractRepository:
        return self._inner.contracts

    @property
    def batches(self) -> BatchRepository:
        return self._inner.batches

    @property
    def idempotency_keys(self) -> IdempotencyKeyRepository:
        return self._inner.idempotency_keys

    @property
    def reconciliation_results(self) -> ReconciliationResultRepository:
        return self._inner.reconciliation_results

    @property
    def audit_events(self) -> AuditEventRepository:
        return self._inner.audit_events

    @property
    def reconciliation_run_lock(self) -> ReconciliationRunLock:
        return self._inner.reconciliation_run_lock

    def savepoint(self) -> AbstractContextManager[None]:
        return self._inner.savepoint()

    def __enter__(self) -> Self:
        self._inner.__enter__()
        self._ledger_entries = _PausingLedgerEntryRepository(
            self._inner.ledger_entries, self._after_first_ledger_entry
        )
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._inner.__exit__(exc_type, exc_value, traceback)

    def commit(self) -> None:
        if self._before_commit is not None:
            self._before_commit()
        if self._fail_before_commit:
            raise _FirstImportFailedError
        self._inner.commit()


def test_rn20_concurrent_import_of_the_same_batch_waits_and_returns_already_existing(
    engine: Engine,
    uow: SqlAlchemyUnitOfWork,
    concurrent: ConcurrentUnitOfWork,
) -> None:
    # Arrange
    entries = (make_ledger_entry(transaction_id="TX-1"), make_ledger_entry(transaction_id="TX-2"))
    parsed = make_parsed_batch(*entries)
    pause = Pause()
    first = _PausingUnitOfWork(uow, before_commit=pause)
    with ThreadPoolExecutor(max_workers=2) as executor:
        try:
            # Act: the first import holds everything uncommitted; the second one starts
            first_import = executor.submit(ImportBatch(first).execute, parsed)
            pause.wait_until_reached()
            second_import = executor.submit(ImportBatch(concurrent.uow).execute, parsed)
            wait_until_backend_waits_on_a_lock(engine, concurrent.pid)
        finally:
            pause.release.set()
        # Assert: no unique violation leaks; the second import sees the committed batch
        assert first_import.result(RESULT_TIMEOUT_SECONDS) == ImportBatchResult(
            batch=parsed.batch, created=True
        )
        assert second_import.result(RESULT_TIMEOUT_SECONDS) == ImportBatchResult(
            batch=parsed.batch, created=False
        )
    assert _stored_ledger_entries(uow) == entries


def test_rn20_concurrent_batches_with_overlapping_keys_in_opposite_order_do_not_deadlock(
    engine: Engine,
    uow: SqlAlchemyUnitOfWork,
    concurrent: ConcurrentUnitOfWork,
) -> None:
    # Arrange: A lists TX-1 then TX-2, B lists TX-2 then TX-1 (different hashes). Written in
    # file order, A would hold TX-1 and wait for TX-2 while B holds TX-2 and waits for TX-1.
    tx_1, tx_2 = make_ledger_entry(transaction_id="TX-1"), make_ledger_entry(transaction_id="TX-2")
    batch_a, batch_b = make_parsed_batch(tx_1, tx_2), make_parsed_batch(tx_2, tx_1)
    pause = Pause()
    first = _PausingUnitOfWork(uow, after_first_ledger_entry=pause)
    with ThreadPoolExecutor(max_workers=2) as executor:
        try:
            # Act: A has written its first key and holds its lock; then B starts
            import_a = executor.submit(ImportBatch(first).execute, batch_a)
            pause.wait_until_reached()
            import_b = executor.submit(ImportBatch(concurrent.uow).execute, batch_b)
            # B must block on its first key, which is A's first key (TX-1) in key order
            wait_until_backend_waits_on_a_lock(engine, concurrent.pid)
        finally:
            pause.release.set()
        # Assert: both finish; a deadlock would abort one with OperationalError
        assert import_a.result(RESULT_TIMEOUT_SECONDS) == ImportBatchResult(
            batch=batch_a.batch, created=True
        )
        assert import_b.result(RESULT_TIMEOUT_SECONDS) == ImportBatchResult(
            batch=batch_b.batch, created=True
        )
    assert _stored_ledger_entries(uow) == (tx_1, tx_2)


def test_rn20_concurrent_import_of_the_same_batch_stores_it_when_the_first_one_rolls_back(
    engine: Engine,
    uow: SqlAlchemyUnitOfWork,
    concurrent: ConcurrentUnitOfWork,
) -> None:
    # Arrange: the first import writes the batch row and its records, then fails uncommitted
    entries = (make_ledger_entry(transaction_id="TX-1"), make_ledger_entry(transaction_id="TX-2"))
    parsed = make_parsed_batch(*entries)
    pause = Pause()
    first = _PausingUnitOfWork(uow, before_commit=pause, fail_before_commit=True)
    with ThreadPoolExecutor(max_workers=2) as executor:
        try:
            # Act: the second import blocks on the uncommitted batch row of the first one
            first_import = executor.submit(ImportBatch(first).execute, parsed)
            pause.wait_until_reached()
            second_import = executor.submit(ImportBatch(concurrent.uow).execute, parsed)
            wait_until_backend_waits_on_a_lock(engine, concurrent.pid)
        finally:
            pause.release.set()
        # Assert: the first rolled back; the waiting insert then stores the batch for real
        with pytest.raises(_FirstImportFailedError):
            first_import.result(RESULT_TIMEOUT_SECONDS)
        assert second_import.result(RESULT_TIMEOUT_SECONDS) == ImportBatchResult(
            batch=parsed.batch, created=True
        )
    assert _stored_batch(uow, parsed.content_hash) == parsed.batch
    assert _stored_ledger_entries(uow) == entries
