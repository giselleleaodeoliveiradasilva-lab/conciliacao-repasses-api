"""Ports of the application layer: repositories and unit of work (ADR-0001, ADR-0007).

Defined as `typing.Protocol`, so implementations (SQLAlchemy in the infrastructure, in-memory
fakes in tests) satisfy them structurally. Only domain types and the plain records of this
module cross these ports: ORM models never leave the infrastructure.
"""

from contextlib import AbstractContextManager
from dataclasses import dataclass
from types import TracebackType
from typing import Protocol, Self

from conciliacao.domain.batch import Batch
from conciliacao.domain.contract import Contract
from conciliacao.domain.entities import LedgerEntry, Settlement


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
