"""Use case `ImportBatch`: store a parsed batch and its records once (RN-20, RN-21)."""

from dataclasses import dataclass

from conciliacao.application.ports import UnitOfWork
from conciliacao.domain.batch import Batch, ParsedBatch
from conciliacao.domain.entities import LedgerEntry, Settlement


@dataclass(frozen=True, slots=True)
class ImportBatchResult:
    """Outcome of `ImportBatch`.

    Attributes:
        batch: The stored batch: the new one, or the one already stored with the same hash.
        created: ``True`` if the batch was stored by this call; ``False`` if a batch with
            the same hash already existed and nothing was written (RN-20).
    """

    batch: Batch
    created: bool


def _write_order(record: LedgerEntry | Settlement) -> tuple[str, str]:
    """Business key of the record (RN-21), used as the deterministic write order (RN-20)."""
    if isinstance(record, LedgerEntry):
        return (record.source, record.transaction_id)
    return (record.source, record.settlement_id)


class ImportBatch:
    """Import a `ParsedBatch` in a single unit of work (RN-20, RN-21).

    - A batch whose hash is already stored is not written again: the stored batch is
      returned with ``created=False`` and no record is written (RN-20).
    - Otherwise the batch row is written first and then the records, sorted by business
      key: ``(source, transaction_id)`` for ledger entries and ``(source, settlement_id)``
      for settlements (plain `str` order). Every concurrent import thus takes the row locks
      of overlapping keys in the same order, so two batches cannot wait on each other in a
      cycle (no deadlock, RN-20). Then the unit of work is committed.
    - Writing the batch row first also serializes two imports of the same batch: the second
      one waits on the first one's batch row and, once that commits, gets ``False`` from
      `BatchRepository.add` and returns the stored batch with ``created=False``.
    - A `ConflictingRecordError` is never caught: it leaves the unit of work, which rolls
      back everything, batch row included (RN-21).
    """

    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    def execute(self, parsed: ParsedBatch) -> ImportBatchResult:
        """Store `parsed` and its records unless a batch with its hash exists.

        Raises:
            ConflictingRecordError: A record exists with the same key and different content
                (RN-21); nothing is written.
        """
        with self._uow as uow:
            result = self.apply(uow, parsed)
            if result.created:
                uow.commit()
        return result

    @classmethod
    def apply(cls, uow: UnitOfWork, parsed: ParsedBatch) -> ImportBatchResult:
        """Do the import inside the already open `uow`, without committing.

        Used by `execute` and, for RN-22, inside the transaction of `RunIdempotently`.

        Raises:
            ConflictingRecordError: A record exists with the same key and different content
                (RN-21); the caller must roll back what was written.
        """
        existing = uow.batches.find_by_hash(parsed.content_hash)
        if existing is not None:
            return ImportBatchResult(batch=existing, created=False)
        if not uow.batches.add(parsed.batch):
            # A concurrent import committed the same hash after the lookup above.
            return ImportBatchResult(batch=cls._stored(uow, parsed), created=False)
        for record in sorted(parsed.records, key=_write_order):
            if isinstance(record, LedgerEntry):
                uow.ledger_entries.add(record)
            else:
                uow.settlements.add(record)
        return ImportBatchResult(batch=parsed.batch, created=True)

    @staticmethod
    def _stored(uow: UnitOfWork, parsed: ParsedBatch) -> Batch:
        stored = uow.batches.find_by_hash(parsed.content_hash)
        if stored is None:
            # Batches are never deleted (RN-34): `add` reporting one that cannot be read
            # means the repository is broken, not a business situation.
            raise RuntimeError(f"batch {parsed.content_hash} reported as existing but not found")
        return stored
