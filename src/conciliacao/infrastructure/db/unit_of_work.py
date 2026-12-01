"""SQLAlchemy implementation of the `UnitOfWork` port (skill `padrao-api-persistencia` §2)."""

from collections.abc import Iterator
from contextlib import contextmanager
from types import TracebackType
from typing import Self

from sqlalchemy.orm import Session, sessionmaker

from conciliacao.infrastructure.db.repositories import (
    SqlAlchemyAuditEventRepository,
    SqlAlchemyBatchRepository,
    SqlAlchemyContractRepository,
    SqlAlchemyIdempotencyKeyRepository,
    SqlAlchemyLedgerEntryRepository,
    SqlAlchemyReconciliationResultRepository,
    SqlAlchemyReconciliationRunLock,
    SqlAlchemySettlementRepository,
)


class _Transaction:
    """Session of one ``with`` block and the repositories bound to it."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.ledger_entries = SqlAlchemyLedgerEntryRepository(session)
        self.settlements = SqlAlchemySettlementRepository(session)
        self.contracts = SqlAlchemyContractRepository(session)
        self.batches = SqlAlchemyBatchRepository(session)
        self.idempotency_keys = SqlAlchemyIdempotencyKeyRepository(session)
        self.reconciliation_results = SqlAlchemyReconciliationResultRepository(session)
        self.audit_events = SqlAlchemyAuditEventRepository(session)
        self.reconciliation_run_lock = SqlAlchemyReconciliationRunLock(session)

    def close_repositories(self) -> None:
        """Make references to the repositories kept after the block fail fast."""
        self.ledger_entries.close()
        self.settlements.close()
        self.contracts.close()
        self.batches.close()
        self.idempotency_keys.close()
        self.reconciliation_results.close()
        self.audit_events.close()
        self.reconciliation_run_lock.close()


class SqlAlchemyUnitOfWork:
    """One database transaction per ``with`` block, made durable only by `commit()`.

    Each ``with`` opens a new session from the factory. Leaving the block always rolls back
    what was not committed and closes the session, so a batch interrupted by an exception
    (e.g. `ConflictingRecordError`, RN-21) leaves nothing written; the exception propagates.
    Using the unit of work or a repository reference after the block, or entering it again
    while active (nested ``with``), raises `RuntimeError`.
    """

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        self._transaction: _Transaction | None = None

    def _require_transaction(self) -> _Transaction:
        if self._transaction is None:
            raise RuntimeError("unit of work used outside its with block")
        return self._transaction

    @property
    def ledger_entries(self) -> SqlAlchemyLedgerEntryRepository:
        """Ledger entries of the current transaction."""
        return self._require_transaction().ledger_entries

    @property
    def settlements(self) -> SqlAlchemySettlementRepository:
        """Settlements of the current transaction."""
        return self._require_transaction().settlements

    @property
    def contracts(self) -> SqlAlchemyContractRepository:
        """Contracts of the current transaction."""
        return self._require_transaction().contracts

    @property
    def batches(self) -> SqlAlchemyBatchRepository:
        """Imported batches of the current transaction."""
        return self._require_transaction().batches

    @property
    def idempotency_keys(self) -> SqlAlchemyIdempotencyKeyRepository:
        """``Idempotency-Key`` records of the current transaction (RN-22)."""
        return self._require_transaction().idempotency_keys

    @property
    def reconciliation_results(self) -> SqlAlchemyReconciliationResultRepository:
        """Stored reconciliation results of the current transaction (RN-30)."""
        return self._require_transaction().reconciliation_results

    @property
    def audit_events(self) -> SqlAlchemyAuditEventRepository:
        """Audit trail of the current transaction (RN-31 to RN-33)."""
        return self._require_transaction().audit_events

    @property
    def reconciliation_run_lock(self) -> SqlAlchemyReconciliationRunLock:
        """Lock that serializes reconciliation runs, held until the transaction ends."""
        return self._require_transaction().reconciliation_run_lock

    @contextmanager
    def savepoint(self) -> Iterator[None]:
        """``SAVEPOINT`` in the current transaction (``Session.begin_nested``).

        An exception leaving the block rolls back to the savepoint and propagates; otherwise
        the savepoint is released and its writes wait for `commit`.
        """
        with self._require_transaction().session.begin_nested():
            yield

    def __enter__(self) -> Self:
        if self._transaction is not None:
            raise RuntimeError("unit of work is already active; nested with is not supported")
        self._transaction = _Transaction(self._session_factory())
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        transaction = self._require_transaction()
        self._transaction = None
        transaction.close_repositories()
        session = transaction.session
        try:
            session.rollback()
        finally:
            session.close()

    def commit(self) -> None:
        """Commit every write done so far in the current transaction."""
        self._require_transaction().session.commit()
