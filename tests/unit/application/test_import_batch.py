"""Unit tests of the `ImportBatch` use case with the in-memory fakes (RN-20, RN-21).

Rules: RN-20 (a batch is stored once per hash; reimport writes nothing and returns the
existing batch; records written in deterministic key order) and RN-21 (a conflicting record
rejects the whole batch, batch included).
"""

from datetime import date

import pytest

from conciliacao.application.import_batch import ImportBatch, ImportBatchResult
from conciliacao.application.ports import UnitOfWork
from conciliacao.domain.batch import Batch, BatchType
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import ConflictingRecordError
from tests.builders import brl, make_ledger_entry, make_parsed_batch, make_settlement
from tests.fakes.repositories import InMemoryBatchRepository
from tests.fakes.unit_of_work import FakeUnitOfWork


def _stored_ledger_entries(uow: UnitOfWork) -> tuple[LedgerEntry, ...]:
    with uow:
        return uow.ledger_entries.list_all()


def _stored_settlements(uow: UnitOfWork) -> tuple[Settlement, ...]:
    with uow:
        return uow.settlements.list_all()


def _stored_batch(uow: UnitOfWork, content_hash: str) -> Batch | None:
    with uow:
        return uow.batches.find_by_hash(content_hash)


def _commit_ledger_entries(uow: UnitOfWork, *entries: LedgerEntry) -> None:
    with uow:
        for entry in entries:
            uow.ledger_entries.add(entry)
        uow.commit()


# ---------------------------------------------------------------- new batch


def test_rn20_new_ledger_entries_batch_is_stored_with_its_records() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    entries = (make_ledger_entry(transaction_id="TX-1"), make_ledger_entry(transaction_id="TX-2"))
    parsed = make_parsed_batch(*entries)
    # Act
    result = ImportBatch(uow).execute(parsed)
    # Assert
    assert result == ImportBatchResult(batch=parsed.batch, created=True)
    assert _stored_batch(uow, parsed.content_hash) == parsed.batch
    assert _stored_ledger_entries(uow) == entries
    assert _stored_settlements(uow) == ()


def test_rn20_new_settlements_batch_is_stored_with_its_records() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    settlements = (make_settlement(settlement_id="ST-1"), make_settlement(settlement_id="ST-2"))
    parsed = make_parsed_batch(*settlements)
    # Act
    result = ImportBatch(uow).execute(parsed)
    # Assert
    assert result == ImportBatchResult(batch=parsed.batch, created=True)
    assert parsed.batch.batch_type is BatchType.SETTLEMENTS
    assert _stored_batch(uow, parsed.content_hash) == parsed.batch
    assert _stored_settlements(uow) == settlements
    assert _stored_ledger_entries(uow) == ()


def test_rn20_ledger_entries_are_written_in_source_and_transaction_id_order() -> None:
    # Arrange: fake repositories list in insertion order, so the write order is observable
    uow = FakeUnitOfWork()
    tx_2, tx_10, tx_1 = (
        make_ledger_entry(transaction_id=transaction_id)
        for transaction_id in ("TX-2", "TX-10", "TX-1")
    )
    # Act
    ImportBatch(uow).execute(make_parsed_batch(tx_2, tx_10, tx_1))
    # Assert: plain str order (code point): "TX-1" < "TX-10" < "TX-2"
    assert _stored_ledger_entries(uow) == (tx_1, tx_10, tx_2)


def test_rn20_settlements_are_written_in_source_and_settlement_id_order() -> None:
    # Arrange: transaction ids in the opposite order, so ordering by them would fail
    uow = FakeUnitOfWork()
    st_3 = make_settlement(settlement_id="ST-3", transaction_id="TX-1")
    st_1 = make_settlement(settlement_id="ST-1", transaction_id="TX-3")
    st_2 = make_settlement(settlement_id="ST-2", transaction_id="TX-2")
    # Act
    ImportBatch(uow).execute(make_parsed_batch(st_3, st_1, st_2))
    # Assert
    assert _stored_settlements(uow) == (st_1, st_2, st_3)


def test_rn21_identical_record_already_stored_is_a_noop_in_a_new_batch() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    existing = make_ledger_entry(transaction_id="TX-1")
    _commit_ledger_entries(uow, existing)
    new = make_ledger_entry(transaction_id="TX-2")
    parsed = make_parsed_batch(existing, new)
    # Act
    result = ImportBatch(uow).execute(parsed)
    # Assert
    assert result.created is True
    assert _stored_ledger_entries(uow) == (existing, new)


# ---------------------------------------------------------------- reimport


def test_rn20_reimport_returns_the_existing_batch_as_not_created() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    parsed = make_parsed_batch(make_ledger_entry())
    ImportBatch(uow).execute(parsed)
    # Act
    result = ImportBatch(uow).execute(parsed)
    # Assert
    assert result == ImportBatchResult(batch=parsed.batch, created=False)
    assert _stored_ledger_entries(uow) == (make_ledger_entry(),)


def test_rn20_reimport_writes_no_record() -> None:
    # Arrange: same hash, other records; only "nothing is written" keeps them out
    uow = FakeUnitOfWork()
    first = make_parsed_batch(make_ledger_entry(transaction_id="TX-1"))
    ImportBatch(uow).execute(first)
    same_hash = make_parsed_batch(
        make_ledger_entry(transaction_id="TX-2"), content_hash=first.content_hash
    )
    # Act
    result = ImportBatch(uow).execute(same_hash)
    # Assert
    assert result.created is False
    assert _stored_ledger_entries(uow) == (make_ledger_entry(transaction_id="TX-1"),)


def test_rn20_reimport_returns_the_stored_batch_not_the_parsed_one() -> None:
    # Arrange: the hash does not cover the type; the stored reference wins (RN-20)
    uow = FakeUnitOfWork()
    first = make_parsed_batch(make_ledger_entry())
    ImportBatch(uow).execute(first)
    other_type = make_parsed_batch(make_settlement(), content_hash=first.content_hash)
    # Act
    result = ImportBatch(uow).execute(other_type)
    # Assert
    assert result == ImportBatchResult(batch=first.batch, created=False)
    assert _stored_settlements(uow) == ()


class _AddCountingBatchRepository(InMemoryBatchRepository):
    adds = 0

    def add(self, batch: Batch) -> bool:
        type(self).adds += 1
        return super().add(batch)


class _AddCountingUnitOfWork(FakeUnitOfWork):
    def _new_batch_repository(self, records: dict[str, Batch]) -> InMemoryBatchRepository:
        return _AddCountingBatchRepository(records)


def test_rn20_reimport_does_not_even_attempt_to_insert_the_batch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange: an insert attempt, even a skipped one, is a write statement (and consumes an
    # identity value in PostgreSQL); the existing hash must be detected by the lookup
    monkeypatch.setattr(_AddCountingBatchRepository, "adds", 0)
    uow = _AddCountingUnitOfWork()
    parsed = make_parsed_batch(make_ledger_entry())
    ImportBatch(uow).execute(parsed)
    # Act
    ImportBatch(uow).execute(parsed)
    # Assert: only the first import tried to insert
    assert _AddCountingBatchRepository.adds == 1


class _ConcurrentImportBatchRepository(InMemoryBatchRepository):
    """A concurrent import of the same batch commits between `find_by_hash` and `add`."""

    concurrent: Batch | None = None

    def add(self, batch: Batch) -> bool:
        if self.concurrent is not None:
            super().add(self.concurrent)
        return super().add(batch)


class _ConcurrentImportUnitOfWork(FakeUnitOfWork):
    def __init__(self, concurrent: Batch | None) -> None:
        super().__init__()
        self._concurrent = concurrent

    def _new_batch_repository(self, records: dict[str, Batch]) -> InMemoryBatchRepository:
        repository = _ConcurrentImportBatchRepository(records)
        repository.concurrent = self._concurrent
        return repository


def test_rn20_batch_stored_concurrently_after_the_lookup_is_returned_as_not_created() -> None:
    # Arrange: what PostgreSQL does when ON CONFLICT DO NOTHING skips the batch row
    stored_by_other_import = make_parsed_batch(make_ledger_entry(transaction_id="TX-9")).batch
    parsed = make_parsed_batch(
        make_ledger_entry(), content_hash=stored_by_other_import.content_hash
    )
    uow = _ConcurrentImportUnitOfWork(concurrent=stored_by_other_import)
    # Act
    result = ImportBatch(uow).execute(parsed)
    # Assert: records are not written and nothing is committed
    assert result == ImportBatchResult(batch=stored_by_other_import, created=False)
    assert _stored_ledger_entries(uow) == ()


class _LosingBatchRepository(InMemoryBatchRepository):
    """Reports the batch as existing but never finds it: an impossible database state."""

    def add(self, batch: Batch) -> bool:
        return False


class _LosingUnitOfWork(FakeUnitOfWork):
    def _new_batch_repository(self, records: dict[str, Batch]) -> InMemoryBatchRepository:
        return _LosingBatchRepository(records)


def test_rn20_batch_reported_as_existing_but_not_found_is_an_error() -> None:
    # Arrange
    uow = _LosingUnitOfWork()
    # Act / Assert
    with pytest.raises(RuntimeError, match="not found"):
        ImportBatch(uow).execute(make_parsed_batch(make_ledger_entry()))
    assert _stored_ledger_entries(uow) == ()


# ---------------------------------------------------------------- conflict


class _CommitCountingUnitOfWork(FakeUnitOfWork):
    commits = 0

    def commit(self) -> None:
        self.commits += 1
        super().commit()


def _import_with_conflict_in_the_middle(uow: UnitOfWork) -> tuple[str, LedgerEntry]:
    """Commit TX-2, then import TX-1, a different TX-2 and TX-3; return hash and TX-2."""
    stored = make_ledger_entry(transaction_id="TX-2")
    _commit_ledger_entries(uow, stored)
    parsed = make_parsed_batch(
        make_ledger_entry(transaction_id="TX-3"),
        make_ledger_entry(transaction_id="TX-2", transaction_date=date(2026, 3, 11)),
        make_ledger_entry(transaction_id="TX-1", gross_amount=brl("1.00")),
    )
    with pytest.raises(ConflictingRecordError, match="TX-2"):
        ImportBatch(uow).execute(parsed)
    return parsed.content_hash, stored


def test_rn21_conflicting_record_rejects_the_whole_batch_and_the_batch_itself() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    # Act
    content_hash, stored = _import_with_conflict_in_the_middle(uow)
    # Assert: TX-1 (written before the conflict) is gone too, and so is the batch
    assert _stored_ledger_entries(uow) == (stored,)
    assert _stored_batch(uow, content_hash) is None


def test_rn21_conflicting_record_is_not_caught_and_nothing_is_committed() -> None:
    # Arrange
    uow = _CommitCountingUnitOfWork()
    # Act
    _import_with_conflict_in_the_middle(uow)
    # Assert: only the arrange commit; the use case never reached its own commit
    assert uow.commits == 1


def test_rn20_rn21_batch_rejected_by_conflict_can_be_imported_after_the_fix() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _commit_ledger_entries(uow, make_ledger_entry(transaction_id="TX-1"))
    conflicting = make_parsed_batch(
        make_ledger_entry(transaction_id="TX-1", gross_amount=brl("1.00"))
    )
    with pytest.raises(ConflictingRecordError):
        ImportBatch(uow).execute(conflicting)
    # Act: the same hash is not remembered after the rejection
    with pytest.raises(ConflictingRecordError):
        ImportBatch(uow).execute(conflicting)
    # Assert
    assert _stored_batch(uow, conflicting.content_hash) is None
