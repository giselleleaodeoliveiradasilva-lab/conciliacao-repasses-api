"""Ports of the application layer: repositories, unit of work, clock and identifiers.

ADR-0001, ADR-0007.

Defined as `typing.Protocol`, so implementations (SQLAlchemy in the infrastructure, in-memory
fakes in tests) satisfy them structurally. Only domain types and the plain records of this
module cross these ports: ORM models never leave the infrastructure.
"""

from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from types import TracebackType
from typing import Literal, Protocol, Self
from uuid import UUID

from conciliacao.domain.audit import AuditEvent
from conciliacao.domain.batch import Batch
from conciliacao.domain.contract import Contract
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.stored_result import StoredReconciliationResult

type StoredRecordType = Literal["audit_event", "reconciliation_result"]
"""Kind of stored record that `UnreadableStoredRecordError` reports."""


class UnreadableStoredRecordError(Exception):
    """A stored row cannot be read as a valid record (RN-42; ADR-0019).

    Raised by the reads of the repositories (`AuditEventRepository.list_all`,
    `ReconciliationResultRepository.list_all` and `find_by_id`) when a row changed outside
    the application (e.g. directly in the database) passes the database checks but not the
    domain validation, or cannot even be loaded (an instant or date that Python does not
    represent). Defined here, in the contract of the ports, because the infrastructure
    raises it and the API maps it, and the API cannot import the infrastructure.

    The message names only the kind and the id of the row, never its content; the error of
    the domain that refused the row, if any, is chained as ``__cause__``.

    Attributes:
        record_type: The kind of the row.
        record_id: Its identifier (``event_id`` or ``result_id``, ``uuid NOT NULL`` columns,
            so always readable).
    """

    def __init__(self, record_type: StoredRecordType, record_id: UUID) -> None:
        super().__init__(f"stored {record_type} {record_id} cannot be read as a valid record")
        self.record_type: StoredRecordType = record_type
        self.record_id = record_id


class DatabaseUnavailableError(Exception):
    """The database did not answer the readiness check (ADR-0021).

    Raised by `DatabaseProbe.ping`; defined here, as `UnreadableStoredRecordError`, because the
    infrastructure raises it and the API maps it (HTTP 503). The message is fixed: the error
    of the database (which may name the host, the user or the SQL) is never chained, only its
    type is kept.

    Attributes:
        cause_type: Qualified name of the type of the database error, e.g.
            ``sqlalchemy.exc.OperationalError``.
    """

    def __init__(self, cause_type: str) -> None:
        super().__init__("the database did not answer")
        self.cause_type = cause_type


class DatabaseProbe(Protocol):
    """Checks that the database answers, for ``GET /health/ready`` (ADR-0021)."""

    def ping(self) -> None:
        """Run a trivial query on the database (``SELECT 1``).

        Raises:
            DatabaseUnavailableError: The database did not answer.
        """
        ...


class Clock(Protocol):
    """Source of the current instant, injected (RN-16, RN-40).

    Neither the domain nor the use cases read the system clock: tests use a deterministic
    fake and production uses the infrastructure implementation.
    """

    def now(self) -> datetime:
        """Return the current instant, timezone-aware, in UTC (RN-40)."""
        ...


class IdGenerator(Protocol):
    """Source of new identifiers for events and results, injected (RN-16)."""

    def new_id(self) -> UUID:
        """Return a new random identifier (UUID4)."""
        ...


class LedgerEntryRepository(Protocol):
    """Ledger entries, unique by ``(source, transaction_id)`` (RN-21)."""

    def add(self, entry: LedgerEntry) -> None:
        """Store `entry` unless an identical one already exists (RN-21).

        "Identical" is full equality of the domain entity. An existing entry with the same
        key and different content is never overwritten.

        Raises:
            ConflictingRecordError: An entry with the same key and different content exists.
        """
        ...

    def list_all(self) -> tuple[LedgerEntry, ...]:
        """Return every ledger entry, in insertion order (deterministic, RN-16)."""
        ...


class SettlementRepository(Protocol):
    """Settlements, unique by ``(source, settlement_id)`` (RN-21)."""

    def add(self, settlement: Settlement) -> None:
        """Store `settlement` unless an identical one already exists (RN-21).

        "Identical" is full equality of the domain entity, including the optional
        `gross_amount`. An existing settlement with the same key and different content is
        never overwritten.

        Raises:
            ConflictingRecordError: A settlement with the same key and different content
                exists.
        """
        ...

    def list_all(self) -> tuple[Settlement, ...]:
        """Return every settlement, in insertion order (deterministic, RN-16)."""
        ...


class ContractRepository(Protocol):
    """Contracts. There is no identity rule for contracts: every `add` stores a new one."""

    def add(self, contract: Contract) -> None:
        """Store `contract`."""
        ...

    def list_all(self) -> tuple[Contract, ...]:
        """Return every contract, in insertion order (deterministic, RN-16)."""
        ...


class BatchRepository(Protocol):
    """Imported batches, unique by ``content_hash`` (RN-20, ADR-0005)."""

    def add(self, batch: Batch) -> bool:
        """Store `batch` unless a batch with the same `content_hash` already exists (RN-20).

        The stored batch is never overwritten. Under concurrency, a batch with the same hash
        being written by another transaction makes this call wait for it: if it commits,
        `batch` is not stored; if it rolls back, `batch` is stored.

        Returns:
            ``True`` if `batch` was stored; ``False`` if a batch with its hash exists.
        """
        ...

    def find_by_hash(self, content_hash: str) -> Batch | None:
        """Return the batch with `content_hash`, or ``None`` if there is none (RN-20)."""
        ...


@dataclass(frozen=True, slots=True)
class StoredResponse:
    """A response kept for an ``Idempotency-Key`` and replayed as is (RN-22).

    Attributes:
        status_code: HTTP status (only 200, 201 and the 409 of `ConflictingRecordError`).
        media_type: Media type of the body, e.g. ``application/json``.
        body: Bytes of the body, exactly as first answered.
    """

    status_code: int
    media_type: str
    body: bytes


@dataclass(frozen=True, slots=True)
class IdempotencyRecord:
    """An ``Idempotency-Key`` of a route and the request that claimed it (RN-22).

    Attributes:
        route: Scope of the key: method and path, e.g. ``POST /batches``.
        key: The ``Idempotency-Key`` as sent.
        request_hash: SHA-256 (lowercase hex) of the request, see `request_fingerprint`.
        response: The stored response, or ``None`` while the claim is pending (visible only
            inside the transaction that claimed it).
    """

    route: str
    key: str
    request_hash: str
    response: StoredResponse | None


class IdempotencyKeyRepository(Protocol):
    """``Idempotency-Key`` records, unique by ``(route, key)`` (RN-22).

    Keys are never deleted nor expire. A key is claimed and completed in the transaction of
    the effect it protects, so a committed key always has its response.
    """

    def claim(self, route: str, key: str, request_hash: str) -> bool:
        """Insert a pending record for ``(route, key)`` unless one exists.

        Under concurrency, a record with the same ``(route, key)`` written by another
        uncommitted transaction makes this call wait for it: if it commits, nothing is
        inserted; if it rolls back, the record is inserted. The stored record is never
        overwritten.

        Returns:
            ``True`` if this call claimed the key; ``False`` if a record already exists.
        """
        ...

    def find(self, route: str, key: str) -> IdempotencyRecord | None:
        """Return the record of ``(route, key)``, or ``None`` if there is none."""
        ...

    def complete(self, route: str, key: str, response: StoredResponse) -> None:
        """Store `response` in the pending record of ``(route, key)``.

        Raises:
            RuntimeError: There is no pending record for ``(route, key)`` (never claimed, or
                already completed).
        """
        ...


class ReconciliationResultRepository(Protocol):
    """Stored reconciliation results: append-only, one linear history per key (RN-30, RN-32).

    Only insertion and reading: a stored result is never changed nor removed (RN-34).
    """

    def add(self, result: StoredReconciliationResult) -> None:
        """Store `result` as the new current result of its key (RN-30).

        `result.previous_result_id` must be the id of the current result of the key, or
        ``None`` when the key has no result yet. The previous result is kept unchanged.

        Under concurrency, two transactions may both see the same current result. The
        database implementation then makes the second insert wait for the first transaction
        and, if it commits, fails the second one on the linear-history constraints (the
        history never forks); that failure is raised as `StaleReconciliationResultError`
        too (ADR-0015). Other integrity errors are not translated.

        Raises:
            StaleReconciliationResultError: The previous result given is not the current
                result of the key, or a concurrent transaction committed a newer one; nothing
                is stored and, in the database, the transaction can only be rolled back.
        """
        ...

    def current(self, key: MatchKey) -> StoredReconciliationResult | None:
        """Return the current (most recent) result of `key`, or ``None`` if it has none."""
        ...

    def find_by_id(self, result_id: UUID) -> StoredReconciliationResult | None:
        """Return the result with `result_id`, current or not, or ``None`` if there is none.

        Used by the manual actions, which reference a result by its id (RN-30, ADR-0017).

        Raises:
            UnreadableStoredRecordError: The row of `result_id` cannot be read as a valid
                result (ADR-0019).
        """
        ...

    def list_all(self) -> tuple[StoredReconciliationResult, ...]:
        """Return every stored result, in insertion order (deterministic, RN-16).

        Raises:
            UnreadableStoredRecordError: A row cannot be read as a valid result (ADR-0019).
        """
        ...


@dataclass(frozen=True, slots=True)
class UnreadableAuditEvent:
    """A stored audit event whose row cannot be rebuilt as an `AuditEvent` (RN-33).

    Returned only by `AuditEventRepository.list_for_verification`, so that a tampered row
    that passes the database checks but not the domain validation (e.g. an author made only
    of U+00A0, or an instant that Python cannot represent, such as ``'infinity'``) is
    pointed at by the chain verification instead of aborting it (ADR-0015).

    Attributes:
        event_id: The `event_id` of the row. In PostgreSQL the column is ``uuid NOT NULL``,
            so the identifier itself is always readable.
    """

    event_id: UUID


class ReconciliationRunLock(Protocol):
    """Lock that serializes reconciliation runs (RN-23, ADR-0015).

    It reads and writes no data. Taken at the start of the run transaction, before any
    read, and held until the transaction ends.
    """

    def acquire(self) -> None:
        """Wait until no other transaction holds the lock, then hold it until this ends.

        Acquiring it again in the same transaction does not wait. The lock order is always
        run lock, then audit chain lock (`AuditEventRepository.last_for_append`).
        """
        ...


class AuditEventRepository(Protocol):
    """The audit trail: a single global chain, append-only (RN-31 to RN-33).

    Only insertion and reading: an event is never changed nor removed (RN-32, RN-34).
    """

    def last_for_append(self) -> AuditEvent | None:
        """Serialize appends to the chain and return its last event (RN-33).

        From this call until the end of the transaction, any other transaction calling it
        waits; so the event returned stays the last one until this transaction appends its
        own events and ends. Call it before computing the hash of a new event.

        Returns:
            The most recently inserted event, or ``None`` if the chain is empty.
        """
        ...

    def add(self, event: AuditEvent) -> None:
        """Append `event`, already chained and hashed by the application (RN-33).

        The repository does not check that `event.previous_hash` is the hash of the last
        event: only `AppendAuditEvent` may call it, after `last_for_append`. A wrong link is
        stored as given and reported later by `VerifyAuditChain`.
        """
        ...

    def list_all(self) -> tuple[AuditEvent, ...]:
        """Return every event in insertion order, which is the chain order (RN-33).

        Raises:
            UnreadableStoredRecordError: A row cannot be read as a valid event; the chain
                verification reads it with `list_for_verification` instead (ADR-0019).
        """
        ...

    def list_for_verification(self) -> tuple[AuditEvent | UnreadableAuditEvent, ...]:
        """Return every event in insertion order, for the chain verification (RN-33).

        Like `list_all`, except that a row that cannot be rebuilt as a valid `AuditEvent`
        comes back as an `UnreadableAuditEvent` at its position instead of raising.
        """
        ...


class UnitOfWork(Protocol):
    """One transaction over the repositories (skill `padrao-api-persistencia` §2).

    Use as a context manager. Writes become durable only through an explicit `commit()`;
    leaving the ``with`` block without committing, or through an exception, rolls back
    everything not yet committed, so a batch with a `ConflictingRecordError` is rejected as
    a whole (RN-21). Exceptions are never swallowed. The repositories are available only
    inside the ``with`` block. The same object may be entered again for a new transaction.
    """

    @property
    def ledger_entries(self) -> LedgerEntryRepository:
        """Ledger entries of the current transaction."""
        ...

    @property
    def settlements(self) -> SettlementRepository:
        """Settlements of the current transaction."""
        ...

    @property
    def contracts(self) -> ContractRepository:
        """Contracts of the current transaction."""
        ...

    @property
    def batches(self) -> BatchRepository:
        """Imported batches of the current transaction."""
        ...

    @property
    def idempotency_keys(self) -> IdempotencyKeyRepository:
        """``Idempotency-Key`` records of the current transaction (RN-22)."""
        ...

    @property
    def reconciliation_results(self) -> ReconciliationResultRepository:
        """Stored reconciliation results of the current transaction (RN-30)."""
        ...

    @property
    def audit_events(self) -> AuditEventRepository:
        """Audit trail of the current transaction (RN-31 to RN-33)."""
        ...

    @property
    def reconciliation_run_lock(self) -> ReconciliationRunLock:
        """Lock that serializes reconciliation runs, bound to the current transaction."""
        ...

    def savepoint(self) -> AbstractContextManager[None]:
        """Nested part of the current transaction, for use in a ``with`` block.

        An exception leaving the block undoes only what was written inside it, then
        propagates; the transaction goes on with what was written before. Without an
        exception, the writes are kept (still subject to `commit`). Used by RN-22 to undo a
        batch with a `ConflictingRecordError` while keeping the claimed key.
        """
        ...

    def __enter__(self) -> Self:
        """Begin a transaction."""
        ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Roll back whatever was not committed and end the transaction."""
        ...

    def commit(self) -> None:
        """Make every write done so far in this transaction durable."""
        ...
