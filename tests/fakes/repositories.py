"""In-memory repositories with the semantics of the SQLAlchemy ones.

Parity, checked by `tests.contracts.unit_of_work_contract`, covers RN-21 (no-op, conflict,
nothing overwritten), RN-20 (one batch per content hash, never overwritten), RN-22 (one
idempotency key per route, claimed then completed; savepoints), RN-30 (linear history of
results per key, `StaleReconciliationResultError`), RN-32/RN-33 (audit events: insertion
and reading only, insertion order), RN-23 (the run lock: reentrant, no data), rollback, the
guard against use outside the ``with`` block and the insertion read order (RN-16). It does
NOT cover database constraints (CHECK, NUMERIC(18,2) overflow): those protect boundary
validation (RN-41) and are tested only against PostgreSQL. Nor does it reproduce the
advisory locks of `last_for_append` and of the run lock, nor rows that cannot be read back
(`UnreadableAuditEvent`): a fake transaction never runs concurrently with another, and every
record it holds was built by the domain.

Records live in insertion-ordered collections handed over by `FakeUnitOfWork`, which keeps
the committed state and discards uncommitted copies on rollback.
"""

from dataclasses import replace
from uuid import UUID

from conciliacao.application.ports import (
    IdempotencyRecord,
    StoredResponse,
    UnreadableAuditEvent,
)
from conciliacao.domain.audit import AuditEvent
from conciliacao.domain.batch import Batch
from conciliacao.domain.contract import Contract
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import ConflictingRecordError, StaleReconciliationResultError
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.stored_result import StoredReconciliationResult


def _add_unique[K, E](records: dict[K, E], key: K, record: E, description: str) -> None:
    """Insert `record` under `key`; no-op if identical, conflict if different (RN-21)."""
    if key not in records:
        records[key] = record
    elif records[key] != record:
        raise ConflictingRecordError(f"{description} already exists with different content")


class _ClosableRepository:
    """Repository that refuses use after its unit of work block ends, like the SQL one."""

    _closed = False

    def close(self) -> None:
        self._closed = True

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("repository used outside its with block")


class InMemoryLedgerEntryRepository(_ClosableRepository):
    """`LedgerEntryRepository` keyed by ``(source, transaction_id)``."""

    def __init__(self, records: dict[tuple[str, str], LedgerEntry]) -> None:
        self.records = records

    def add(self, entry: LedgerEntry) -> None:
        self._require_open()
        key = (entry.source, entry.transaction_id)
        _add_unique(self.records, key, entry, f"ledger entry {key!r}")

    def list_all(self) -> tuple[LedgerEntry, ...]:
        self._require_open()
        return tuple(self.records.values())


class InMemorySettlementRepository(_ClosableRepository):
    """`SettlementRepository` keyed by ``(source, settlement_id)``."""

    def __init__(self, records: dict[tuple[str, str], Settlement]) -> None:
        self.records = records

    def add(self, settlement: Settlement) -> None:
        self._require_open()
        key = (settlement.source, settlement.settlement_id)
        _add_unique(self.records, key, settlement, f"settlement {key!r}")

    def list_all(self) -> tuple[Settlement, ...]:
        self._require_open()
        return tuple(self.records.values())


class InMemoryContractRepository(_ClosableRepository):
    """`ContractRepository`: no identity rule, every `add` appends."""

    def __init__(self, records: list[Contract]) -> None:
        self.records = records

    def add(self, contract: Contract) -> None:
        self._require_open()
        self.records.append(contract)

    def list_all(self) -> tuple[Contract, ...]:
        self._require_open()
        return tuple(self.records)


class InMemoryBatchRepository(_ClosableRepository):
    """`BatchRepository` keyed by ``content_hash``; the stored batch is never overwritten."""

    def __init__(self, records: dict[str, Batch]) -> None:
        self.records = records

    def add(self, batch: Batch) -> bool:
        self._require_open()
        if batch.content_hash in self.records:
            return False
        self.records[batch.content_hash] = batch
        return True

    def find_by_hash(self, content_hash: str) -> Batch | None:
        self._require_open()
        return self.records.get(content_hash)


class InMemoryIdempotencyKeyRepository(_ClosableRepository):
    """`IdempotencyKeyRepository` keyed by ``(route, key)``; records are never overwritten."""

    def __init__(self, records: dict[tuple[str, str], IdempotencyRecord]) -> None:
        self.records = records

    def claim(self, route: str, key: str, request_hash: str) -> bool:
        self._require_open()
        if (route, key) in self.records:
            return False
        self.records[(route, key)] = IdempotencyRecord(route, key, request_hash, response=None)
        return True

    def find(self, route: str, key: str) -> IdempotencyRecord | None:
        self._require_open()
        return self.records.get((route, key))

    def complete(self, route: str, key: str, response: StoredResponse) -> None:
        self._require_open()
        record = self.records.get((route, key))
        if record is None or record.response is not None:
            raise RuntimeError(f"no pending idempotency key of {route} to complete")
        self.records[(route, key)] = replace(record, response=response)


class InMemoryReconciliationResultRepository(_ClosableRepository):
    """`ReconciliationResultRepository`: append-only list, one linear history per key."""

    def __init__(self, records: list[StoredReconciliationResult]) -> None:
        self.records = records

    def add(self, result: StoredReconciliationResult) -> None:
        self._require_open()
        current = self.current(result.key)
        expected = None if current is None else current.result_id
        if result.previous_result_id != expected:
            raise StaleReconciliationResultError(
                f"result of {(result.key.source, result.key.transaction_id)!r} must point to "
                "the current result of its key"
            )
        self.records.append(result)

    def current(self, key: MatchKey) -> StoredReconciliationResult | None:
        self._require_open()
        return next((result for result in reversed(self.records) if result.key == key), None)

    def find_by_id(self, result_id: UUID) -> StoredReconciliationResult | None:
        self._require_open()
        return next((result for result in self.records if result.result_id == result_id), None)

    def list_all(self) -> tuple[StoredReconciliationResult, ...]:
        self._require_open()
        return tuple(self.records)


class InMemoryAuditEventRepository(_ClosableRepository):
    """`AuditEventRepository`: append-only list in insertion (chain) order."""

    def __init__(self, records: list[AuditEvent]) -> None:
        self.records = records

    def last_for_append(self) -> AuditEvent | None:
        self._require_open()
        return self.records[-1] if self.records else None

    def add(self, event: AuditEvent) -> None:
        self._require_open()
        self.records.append(event)

    def list_all(self) -> tuple[AuditEvent, ...]:
        self._require_open()
        return tuple(self.records)

    def list_for_verification(self) -> tuple[AuditEvent | UnreadableAuditEvent, ...]:
        self._require_open()
        return tuple(self.records)


class InMemoryReconciliationRunLock(_ClosableRepository):
    """`ReconciliationRunLock`: no concurrency in the fakes, so it only counts acquisitions."""

    def __init__(self) -> None:
        self.acquisitions = 0

    def acquire(self) -> None:
        self._require_open()
        self.acquisitions += 1
