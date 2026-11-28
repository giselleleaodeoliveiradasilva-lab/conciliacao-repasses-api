"""Ports of the application layer: repositories and unit of work (ADR-0001, ADR-0007).

Defined as `typing.Protocol`, so implementations (SQLAlchemy in the infrastructure, in-memory
fakes in tests) satisfy them structurally. Only domain types cross these ports: ORM models
never leave the infrastructure.
"""

from types import TracebackType
from typing import Protocol, Self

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
