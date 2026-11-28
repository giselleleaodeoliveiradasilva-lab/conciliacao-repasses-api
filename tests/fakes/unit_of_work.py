"""In-memory `UnitOfWork`: explicit commit, rollback of everything not committed (RN-21)."""

from dataclasses import dataclass, field
from types import TracebackType
from typing import Self

from conciliacao.domain.batch import Batch
from conciliacao.domain.contract import Contract
from conciliacao.domain.entities import LedgerEntry, Settlement
from tests.fakes.repositories import (
    InMemoryBatchRepository,
    InMemoryContractRepository,
    InMemoryLedgerEntryRepository,
    InMemorySettlementRepository,
)


@dataclass
class _State:
    ledger_entries: dict[tuple[str, str], LedgerEntry] = field(default_factory=dict)
    settlements: dict[tuple[str, str], Settlement] = field(default_factory=dict)
    contracts: list[Contract] = field(default_factory=list)
    batches: dict[str, Batch] = field(default_factory=dict)

    def copy(self) -> "_State":
        # Entities are immutable, so shallow copies of the collections are enough.
        return _State(
            dict(self.ledger_entries),
            dict(self.settlements),
            list(self.contracts),
            dict(self.batches),
        )


@dataclass
class _Transaction:
    state: _State
    ledger_entries: InMemoryLedgerEntryRepository
    settlements: InMemorySettlementRepository
    contracts: InMemoryContractRepository
    batches: InMemoryBatchRepository


class FakeUnitOfWork:
    """`UnitOfWork` whose transactions work on a copy of the committed state.

    `commit()` publishes the copy; leaving the ``with`` block discards it, so whatever was
    not committed is rolled back, with or without an exception (which is never swallowed).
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

    def _new_batch_repository(self, records: dict[str, Batch]) -> InMemoryBatchRepository:
        """Build the batch repository of a transaction; tests override it to inject races."""
        return InMemoryBatchRepository(records)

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

    def commit(self) -> None:
        self._committed = self._require_transaction().state.copy()
