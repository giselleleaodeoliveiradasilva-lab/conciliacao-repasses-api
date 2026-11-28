"""Ports of the application layer: repositories and unit of work (ADR-0001, ADR-0007).

Defined as `typing.Protocol`, so implementations (SQLAlchemy in the infrastructure, in-memory
fakes in tests) satisfy them structurally. Only domain types cross these ports: ORM models
never leave the infrastructure.
"""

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
