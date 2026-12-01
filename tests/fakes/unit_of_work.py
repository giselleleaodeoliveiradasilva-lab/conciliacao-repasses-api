"""In-memory `UnitOfWork`: explicit commit, rollback of everything not committed (RN-21),
savepoints (RN-22), stored results and audit events (RN-30 to RN-33), run lock (RN-23)."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import TracebackType
from typing import Self

from conciliacao.application.ports import IdempotencyRecord
from conciliacao.domain.audit import AuditEvent
from conciliacao.domain.batch import Batch
from conciliacao.domain.contract import Contract
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.stored_result import StoredReconciliationResult
from tests.fakes.repositories import (
    InMemoryAuditEventRepository,
    InMemoryBatchRepository,
    InMemoryContractRepository,
    InMemoryIdempotencyKeyRepository,
    InMemoryLedgerEntryRepository,
    InMemoryReconciliationResultRepository,
    InMemoryReconciliationRunLock,
    InMemorySettlementRepository,
)


@dataclass
class _State:
    ledger_entries: dict[tuple[str, str], LedgerEntry] = field(default_factory=dict)
    settlements: dict[tuple[str, str], Settlement] = field(default_factory=dict)
    contracts: list[Contract] = field(default_factory=list)
    batches: dict[str, Batch] = field(default_factory=dict)
    idempotency_keys: dict[tuple[str, str], IdempotencyRecord] = field(default_factory=dict)
    reconciliation_results: list[StoredReconciliationResult] = field(default_factory=list)
    audit_events: list[AuditEvent] = field(default_factory=list)

    def copy(self) -> "_State":
        # Entities and records are immutable, so shallow copies of the collections are enough.
        return _State(
            dict(self.ledger_entries),
            dict(self.settlements),
            list(self.contracts),
            dict(self.batches),
            dict(self.idempotency_keys),
            list(self.reconciliation_results),
            list(self.audit_events),
        )

    def restore(self, snapshot: "_State") -> None:
        """Bring back `snapshot` in place: the repositories hold these same collections."""
        self.ledger_entries.clear()
        self.ledger_entries.update(snapshot.ledger_entries)
        self.settlements.clear()
        self.settlements.update(snapshot.settlements)
        self.contracts[:] = snapshot.contracts
        self.batches.clear()
        self.batches.update(snapshot.batches)
        self.idempotency_keys.clear()
        self.idempotency_keys.update(snapshot.idempotency_keys)
        self.reconciliation_results[:] = snapshot.reconciliation_results
        self.audit_events[:] = snapshot.audit_events


@dataclass
class _Transaction:
    state: _State
    ledger_entries: InMemoryLedgerEntryRepository
    settlements: InMemorySettlementRepository
    contracts: InMemoryContractRepository
    batches: InMemoryBatchRepository
    idempotency_keys: InMemoryIdempotencyKeyRepository
    reconciliation_results: InMemoryReconciliationResultRepository
    audit_events: InMemoryAuditEventRepository
    reconciliation_run_lock: InMemoryReconciliationRunLock


class FakeUnitOfWork:
    """`UnitOfWork` whose transactions work on a copy of the committed state.

    `commit()` publishes the copy; leaving the ``with`` block discards it, so whatever was
    not committed is rolled back, with or without an exception (which is never swallowed).
    `savepoint()` snapshots the copy and brings it back if an exception leaves its block.
    Using it or a repository reference after the block, or a nested ``with``, raises
    `RuntimeError`, as in `SqlAlchemyUnitOfWork`.
    """

    def __init__(self) -> None:
        self._committed = _State()
        self._transaction: _Transaction | None = None

    def _require_transaction(self) -> _Transaction:
        if self._transaction is None:
            raise RuntimeError("unit of work used outside its with block")
        return self._transaction

    @property
    def ledger_entries(self) -> InMemoryLedgerEntryRepository:
        return self._require_transaction().ledger_entries

    @property
    def settlements(self) -> InMemorySettlementRepository:
        return self._require_transaction().settlements

    @property
    def contracts(self) -> InMemoryContractRepository:
        return self._require_transaction().contracts

    @property
    def batches(self) -> InMemoryBatchRepository:
        return self._require_transaction().batches

    @property
    def idempotency_keys(self) -> InMemoryIdempotencyKeyRepository:
        return self._require_transaction().idempotency_keys

    @property
    def reconciliation_results(self) -> InMemoryReconciliationResultRepository:
        return self._require_transaction().reconciliation_results

    @property
    def audit_events(self) -> InMemoryAuditEventRepository:
        return self._require_transaction().audit_events

    @property
    def reconciliation_run_lock(self) -> InMemoryReconciliationRunLock:
        return self._require_transaction().reconciliation_run_lock

    def _new_batch_repository(self, records: dict[str, Batch]) -> InMemoryBatchRepository:
        """Build the batch repository of a transaction; tests override it to inject races."""
        return InMemoryBatchRepository(records)

    def _new_idempotency_key_repository(
        self, records: dict[tuple[str, str], IdempotencyRecord]
    ) -> InMemoryIdempotencyKeyRepository:
        """Build the idempotency key repository of a transaction; tests override it."""
        return InMemoryIdempotencyKeyRepository(records)

    def _new_reconciliation_result_repository(
        self, records: list[StoredReconciliationResult]
    ) -> InMemoryReconciliationResultRepository:
        """Build the results repository of a transaction; tests override it to inject races."""
        return InMemoryReconciliationResultRepository(records)

    def _new_reconciliation_run_lock(self) -> InMemoryReconciliationRunLock:
        """Build the run lock of a transaction; tests override it to observe it."""
        return InMemoryReconciliationRunLock()

    def __enter__(self) -> Self:
        if self._transaction is not None:
            raise RuntimeError("unit of work is already active; nested with is not supported")
        state = self._committed.copy()
        self._transaction = _Transaction(
            state=state,
            ledger_entries=InMemoryLedgerEntryRepository(state.ledger_entries),
            settlements=InMemorySettlementRepository(state.settlements),
            contracts=InMemoryContractRepository(state.contracts),
            batches=self._new_batch_repository(state.batches),
            idempotency_keys=self._new_idempotency_key_repository(state.idempotency_keys),
            reconciliation_results=self._new_reconciliation_result_repository(
                state.reconciliation_results
            ),
            audit_events=InMemoryAuditEventRepository(state.audit_events),
            reconciliation_run_lock=self._new_reconciliation_run_lock(),
        )
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        transaction = self._require_transaction()
        self._transaction = None
        transaction.ledger_entries.close()
        transaction.settlements.close()
        transaction.contracts.close()
        transaction.batches.close()
        transaction.idempotency_keys.close()
        transaction.reconciliation_results.close()
        transaction.audit_events.close()
        transaction.reconciliation_run_lock.close()

    @contextmanager
    def savepoint(self) -> Iterator[None]:
        state = self._require_transaction().state
        snapshot = state.copy()
        try:
            yield
        except BaseException:
            state.restore(snapshot)
            raise

    def commit(self) -> None:
        self._committed = self._require_transaction().state.copy()
