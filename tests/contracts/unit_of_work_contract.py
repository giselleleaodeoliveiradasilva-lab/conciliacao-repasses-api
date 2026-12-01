"""Contract of the `UnitOfWork` port and its repositories, shared by every implementation.

Subclass `UnitOfWorkContract` in a ``Test*`` class and provide a ``uow`` fixture returning a
fresh, empty `UnitOfWork`. The same object is entered several times: each ``with`` block is
one transaction, and what one block commits must be visible to the next ones.

Rules: RN-30 (linear, append-only history of results per key), RN-31 to RN-33 (audit
events: insertion and reading only, insertion order, lossless round trip), RN-23 (the run
lock of the reconciliation: acquired inside the transaction, reentrant, no data), RN-21
(uniqueness by business key: identical record is a no-op, different content raises
`ConflictingRecordError`, nothing is overwritten, a batch is atomic), RN-16
(deterministic read order: insertion order), RN-20 (one batch per content hash; a second
batch with the same hash is not stored and the stored one is never overwritten) and RN-22
(one idempotency key per route, claimed then completed in one transaction; savepoints that
undo only their own writes).
"""

from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import cast
from uuid import UUID

import pytest

from conciliacao.application.ports import (
    AuditEventRepository,
    BatchRepository,
    ContractRepository,
    IdempotencyKeyRepository,
    IdempotencyRecord,
    LedgerEntryRepository,
    ReconciliationResultRepository,
    ReconciliationRunLock,
    SettlementRepository,
    StoredResponse,
    UnitOfWork,
)
from conciliacao.domain.audit import GENESIS_HASH, AuditEvent, AuditEventType
from conciliacao.domain.batch import Batch, BatchType
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import ConflictingRecordError, StaleReconciliationResultError
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.money import Money
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus
from conciliacao.domain.stored_result import StoredReconciliationResult
from tests.builders import (
    brl,
    make_audit_event,
    make_contract,
    make_ledger_entry,
    make_settlement,
    make_stored_result,
)


def _usd(amount: str) -> Money:
    return Money(Decimal(amount), "USD")


_LEDGER_ENTRY = make_ledger_entry(source="ACQUIRER_A", transaction_id="TX-1")
_SETTLEMENT = make_settlement(source="ACQUIRER_A", transaction_id="TX-1", settlement_id="ST-1")
_BATCH = Batch(
    source="ACQUIRER_A",
    batch_type=BatchType.LEDGER_ENTRIES,
    content_hash="a2a653d2e232d14c8dfe8f9957077664ea1c24c9473f816b8c7bdb0b6e1f1248",
)
_OTHER_BATCH = Batch(
    source="ACQUIRER_A",
    batch_type=BatchType.SETTLEMENTS,
    content_hash="205a7156fa5953c3e93002262977ef27a3699f0589a53dfe25a794d0042219b0",
)


class _AbortError(Exception):
    """Raised by tests to leave a unit of work through an exception."""


def _commit_ledger_entries(uow: UnitOfWork, *entries: LedgerEntry) -> None:
    with uow:
        for entry in entries:
            uow.ledger_entries.add(entry)
        uow.commit()


def _commit_settlements(uow: UnitOfWork, *settlements: Settlement) -> None:
    with uow:
        for settlement in settlements:
            uow.settlements.add(settlement)
        uow.commit()


def _stored_ledger_entries(uow: UnitOfWork) -> tuple[LedgerEntry, ...]:
    with uow:
        return uow.ledger_entries.list_all()


def _stored_settlements(uow: UnitOfWork) -> tuple[Settlement, ...]:
    with uow:
        return uow.settlements.list_all()


def _write_one_of_each_then_abort(uow: UnitOfWork) -> None:
    with uow:
        uow.ledger_entries.add(_LEDGER_ENTRY)
        uow.settlements.add(_SETTLEMENT)
        uow.contracts.add(make_contract())
        raise _AbortError


def _commit_then_write_then_abort(uow: UnitOfWork, first: LedgerEntry, second: LedgerEntry) -> None:
    with uow:
        uow.ledger_entries.add(first)
        uow.commit()
        uow.ledger_entries.add(second)
        raise _AbortError


def _commit_batch_with_conflict_in_the_middle(uow: UnitOfWork) -> None:
    """Two new records, a record conflicting with `_LEDGER_ENTRY`, one more never reached."""
    with uow:
        uow.ledger_entries.add(make_ledger_entry(transaction_id="TX-2"))
        uow.settlements.add(_SETTLEMENT)
        uow.ledger_entries.add(make_ledger_entry(gross_amount=brl("1.00")))
        uow.ledger_entries.add(make_ledger_entry(transaction_id="TX-3"))
        uow.commit()


def _enter(uow: UnitOfWork) -> None:
    with uow:
        pass


def _ledger_entries_of(uow: UnitOfWork) -> LedgerEntryRepository:
    return uow.ledger_entries


def _settlements_of(uow: UnitOfWork) -> SettlementRepository:
    return uow.settlements


def _contracts_of(uow: UnitOfWork) -> ContractRepository:
    return uow.contracts


def _batches_of(uow: UnitOfWork) -> BatchRepository:
    return uow.batches


def _add_ledger_entry_to(repository: object) -> None:
    cast(LedgerEntryRepository, repository).add(_LEDGER_ENTRY)


def _add_settlement_to(repository: object) -> None:
    cast(SettlementRepository, repository).add(_SETTLEMENT)


def _add_contract_to(repository: object) -> None:
    cast(ContractRepository, repository).add(make_contract())


def _add_batch_to(repository: object) -> None:
    cast(BatchRepository, repository).add(_BATCH)


def _find_batch_in(repository: object) -> None:
    cast(BatchRepository, repository).find_by_hash(_BATCH.content_hash)


def _add_ledger_entry_via(uow: UnitOfWork) -> None:
    uow.ledger_entries.add(_LEDGER_ENTRY)


def _add_settlement_via(uow: UnitOfWork) -> None:
    uow.settlements.add(_SETTLEMENT)


def _add_contract_via(uow: UnitOfWork) -> None:
    uow.contracts.add(make_contract())


def _add_batch_via(uow: UnitOfWork) -> None:
    uow.batches.add(_BATCH)


def _find_batch_via(uow: UnitOfWork) -> None:
    uow.batches.find_by_hash(_BATCH.content_hash)


def _commit_batches(uow: UnitOfWork, *batches: Batch) -> tuple[bool, ...]:
    with uow:
        added = tuple(uow.batches.add(batch) for batch in batches)
        uow.commit()
    return added


def _stored_batch(uow: UnitOfWork, content_hash: str) -> Batch | None:
    with uow:
        return uow.batches.find_by_hash(content_hash)


def _add_batch_then_abort(uow: UnitOfWork) -> None:
    with uow:
        uow.batches.add(_BATCH)
        raise _AbortError


def _commit(uow: UnitOfWork) -> None:
    uow.commit()


_OPERATIONS_OUTSIDE_THE_BLOCK = [
    pytest.param(_add_ledger_entry_via, id="ledger-entries"),
    pytest.param(_add_settlement_via, id="settlements"),
    pytest.param(_add_contract_via, id="contracts"),
    pytest.param(_add_batch_via, id="batches-add"),
    pytest.param(_find_batch_via, id="batches-find"),
    pytest.param(_commit, id="commit"),
]


class UnitOfWorkContract:
    """Behavior every `UnitOfWork` implementation must have (fakes and SQLAlchemy)."""

    # ------------------------------------------------------------------ ledger entries

    def test_rn21_new_ledger_entry_is_stored(self, uow: UnitOfWork) -> None:
        # Act
        _commit_ledger_entries(uow, _LEDGER_ENTRY)
        # Assert
        assert _stored_ledger_entries(uow) == (_LEDGER_ENTRY,)

    def test_rn21_identical_ledger_entry_already_committed_is_ignored(
        self, uow: UnitOfWork
    ) -> None:
        # Arrange
        _commit_ledger_entries(uow, _LEDGER_ENTRY)
        # Act: an equal entity built separately, not the same object
        _commit_ledger_entries(uow, make_ledger_entry(source="ACQUIRER_A", transaction_id="TX-1"))
        # Assert
        assert _stored_ledger_entries(uow) == (_LEDGER_ENTRY,)

    def test_rn21_identical_ledger_entry_in_the_same_transaction_is_ignored(
        self, uow: UnitOfWork
    ) -> None:
        # Act
        _commit_ledger_entries(uow, _LEDGER_ENTRY, _LEDGER_ENTRY)
        # Assert
        assert _stored_ledger_entries(uow) == (_LEDGER_ENTRY,)

    @pytest.mark.parametrize(
        "different",
        [
            pytest.param(
                make_ledger_entry(transaction_date=date(2026, 3, 11)), id="transaction-date"
            ),
            pytest.param(make_ledger_entry(gross_amount=brl("100.01")), id="gross-amount"),
            pytest.param(make_ledger_entry(gross_amount=_usd("100.00")), id="gross-currency"),
        ],
    )
    def test_rn21_ledger_entry_with_same_key_and_different_content_raises_conflict(
        self, uow: UnitOfWork, different: LedgerEntry
    ) -> None:
        # Arrange
        _commit_ledger_entries(uow, _LEDGER_ENTRY)
        # Act / Assert
        with pytest.raises(ConflictingRecordError, match=r"ACQUIRER_A.*TX-1"):
            _commit_ledger_entries(uow, different)

    def test_rn21_conflicting_ledger_entry_does_not_overwrite_the_stored_one(
        self, uow: UnitOfWork
    ) -> None:
        # Arrange
        _commit_ledger_entries(uow, _LEDGER_ENTRY)
        # Act
        with pytest.raises(ConflictingRecordError):
            _commit_ledger_entries(uow, make_ledger_entry(gross_amount=brl("999.99")))
        # Assert
        assert _stored_ledger_entries(uow) == (_LEDGER_ENTRY,)

    def test_rn21_ledger_entries_with_same_transaction_id_and_other_source_are_both_stored(
        self, uow: UnitOfWork
    ) -> None:
        # Arrange
        other_source = make_ledger_entry(source="ACQUIRER_B", transaction_id="TX-1")
        # Act
        _commit_ledger_entries(uow, _LEDGER_ENTRY, other_source)
        # Assert
        assert _stored_ledger_entries(uow) == (_LEDGER_ENTRY, other_source)

    # ------------------------------------------------------------------ settlements

    def test_rn21_new_settlement_is_stored(self, uow: UnitOfWork) -> None:
        # Act
        _commit_settlements(uow, _SETTLEMENT)
        # Assert
        assert _stored_settlements(uow) == (_SETTLEMENT,)

    @pytest.mark.parametrize(
        "settlement",
        [
            pytest.param(_SETTLEMENT, id="without-gross"),
            pytest.param(make_settlement(gross_amount=brl("100.00")), id="with-gross"),
        ],
    )
    def test_rn21_identical_settlement_already_committed_is_ignored(
        self, uow: UnitOfWork, settlement: Settlement
    ) -> None:
        # Arrange
        _commit_settlements(uow, settlement)
        # Act
        _commit_settlements(uow, settlement)
        # Assert
        assert _stored_settlements(uow) == (settlement,)

    def test_rn21_identical_settlement_in_the_same_transaction_is_ignored(
        self, uow: UnitOfWork
    ) -> None:
        # Act
        _commit_settlements(uow, _SETTLEMENT, _SETTLEMENT)
        # Assert
        assert _stored_settlements(uow) == (_SETTLEMENT,)

    @pytest.mark.parametrize(
        ("stored", "different"),
        [
            pytest.param(_SETTLEMENT, make_settlement(transaction_id="TX-2"), id="transaction-id"),
            pytest.param(
                _SETTLEMENT, make_settlement(settlement_date=date(2026, 3, 13)), id="date"
            ),
            pytest.param(_SETTLEMENT, make_settlement(net_amount=brl("97.52")), id="net"),
            pytest.param(
                _SETTLEMENT,
                make_settlement(net_amount=_usd("97.51")),
                id="currency",
            ),
            pytest.param(
                _SETTLEMENT, make_settlement(gross_amount=brl("100.00")), id="gross-added"
            ),
            pytest.param(
                make_settlement(gross_amount=brl("100.00")), _SETTLEMENT, id="gross-removed"
            ),
            pytest.param(
                make_settlement(gross_amount=brl("100.00")),
                make_settlement(gross_amount=brl("100.01")),
                id="gross-changed",
            ),
        ],
    )
    def test_rn21_settlement_with_same_key_and_different_content_raises_conflict(
        self, uow: UnitOfWork, stored: Settlement, different: Settlement
    ) -> None:
        # Arrange
        _commit_settlements(uow, stored)
        # Act / Assert
        with pytest.raises(ConflictingRecordError, match=r"ACQUIRER_A.*ST-1"):
            _commit_settlements(uow, different)

    def test_rn21_conflicting_settlement_does_not_overwrite_the_stored_one(
        self, uow: UnitOfWork
    ) -> None:
        # Arrange
        _commit_settlements(uow, _SETTLEMENT)
        # Act
        with pytest.raises(ConflictingRecordError):
            _commit_settlements(uow, make_settlement(net_amount=brl("1.00")))
        # Assert
        assert _stored_settlements(uow) == (_SETTLEMENT,)

    @pytest.mark.parametrize(
        "other",
        [
            pytest.param(make_settlement(source="ACQUIRER_B", settlement_id="ST-1"), id="source"),
            # Same match key, another statement row: a duplicate charge to be classified by
            # the engine (RN-14), not a conflicting record.
            pytest.param(
                make_settlement(transaction_id="TX-1", settlement_id="ST-2"), id="settlement-id"
            ),
        ],
    )
    def test_rn14_rn21_settlements_with_another_key_are_both_stored(
        self, uow: UnitOfWork, other: Settlement
    ) -> None:
        # Act
        _commit_settlements(uow, _SETTLEMENT, other)
        # Assert
        assert _stored_settlements(uow) == (_SETTLEMENT, other)

    # ------------------------------------------------------------------ contracts

    def test_contract_is_stored_and_listed(self, uow: UnitOfWork) -> None:
        # Arrange
        contract = make_contract()
        # Act
        with uow:
            uow.contracts.add(contract)
            uow.commit()
        # Assert
        with uow:
            assert uow.contracts.list_all() == (contract,)

    def test_identical_contracts_are_both_stored(self, uow: UnitOfWork) -> None:
        # Arrange: contracts have no identity rule; RN-21 does not apply to them
        contract = make_contract()
        # Act
        with uow:
            uow.contracts.add(contract)
            uow.contracts.add(contract)
            uow.commit()
        # Assert
        with uow:
            assert uow.contracts.list_all() == (contract, contract)

    # ------------------------------------------------------------------ batches

    def test_rn20_new_batch_is_stored_and_found_by_hash(self, uow: UnitOfWork) -> None:
        # Act
        added = _commit_batches(uow, _BATCH)
        # Assert
        assert added == (True,)
        assert _stored_batch(uow, _BATCH.content_hash) == _BATCH

    def test_rn20_find_by_unknown_hash_returns_none(self, uow: UnitOfWork) -> None:
        # Arrange
        _commit_batches(uow, _BATCH)
        # Act / Assert
        assert _stored_batch(uow, _OTHER_BATCH.content_hash) is None

    def test_rn20_batches_with_other_hashes_are_all_stored(self, uow: UnitOfWork) -> None:
        # Act
        added = _commit_batches(uow, _BATCH, _OTHER_BATCH)
        # Assert
        assert added == (True, True)
        assert _stored_batch(uow, _BATCH.content_hash) == _BATCH
        assert _stored_batch(uow, _OTHER_BATCH.content_hash) == _OTHER_BATCH

    def test_rn20_batch_with_hash_already_committed_is_not_stored(self, uow: UnitOfWork) -> None:
        # Arrange
        _commit_batches(uow, _BATCH)
        # Act: an equal batch built separately, not the same object
        added = _commit_batches(uow, Batch(_BATCH.source, _BATCH.batch_type, _BATCH.content_hash))
        # Assert
        assert added == (False,)
        assert _stored_batch(uow, _BATCH.content_hash) == _BATCH

    def test_rn20_batch_with_hash_added_in_the_same_transaction_is_not_stored(
        self, uow: UnitOfWork
    ) -> None:
        # Act
        added = _commit_batches(uow, _BATCH, _BATCH)
        # Assert
        assert added == (True, False)
        assert _stored_batch(uow, _BATCH.content_hash) == _BATCH

    def test_rn20_stored_batch_is_never_overwritten_by_one_with_the_same_hash(
        self, uow: UnitOfWork
    ) -> None:
        # Arrange
        _commit_batches(uow, _BATCH)
        other_type = Batch("ACQUIRER_A", BatchType.SETTLEMENTS, _BATCH.content_hash)
        # Act
        added = _commit_batches(uow, other_type)
        # Assert
        assert added == (False,)
        assert _stored_batch(uow, _BATCH.content_hash) == _BATCH

    def test_rn20_batch_is_visible_inside_the_same_unit_of_work(self, uow: UnitOfWork) -> None:
        # Act / Assert
        with uow:
            uow.batches.add(_BATCH)
            assert uow.batches.find_by_hash(_BATCH.content_hash) == _BATCH

    def test_rn20_batch_added_without_commit_is_discarded(self, uow: UnitOfWork) -> None:
        # Arrange
        with uow:
            uow.batches.add(_BATCH)
        # Act / Assert
        assert _stored_batch(uow, _BATCH.content_hash) is None

    def test_rn20_exception_discards_the_batch_and_propagates(self, uow: UnitOfWork) -> None:
        # Act
        with pytest.raises(_AbortError):
            _add_batch_then_abort(uow)
        # Assert
        assert _stored_batch(uow, _BATCH.content_hash) is None

    # ------------------------------------------------------------------ read order

    def test_rn16_list_all_returns_records_in_insertion_order(self, uow: UnitOfWork) -> None:
        # Arrange: inserted against the key order, so key order would fail this test
        entries = (
            make_ledger_entry(transaction_id="TX-9"),
            make_ledger_entry(transaction_id="TX-1"),
        )
        settlements = (make_settlement(settlement_id="ST-9"), make_settlement(settlement_id="ST-1"))
        contracts = (make_contract(source="ACQUIRER_Z"), make_contract(source="ACQUIRER_A"))
        # Act
        with uow:
            uow.ledger_entries.add(entries[0])
            uow.settlements.add(settlements[0])
            uow.contracts.add(contracts[0])
            uow.ledger_entries.add(entries[1])
            uow.settlements.add(settlements[1])
            uow.contracts.add(contracts[1])
            uow.commit()
        # Assert
        with uow:
            assert uow.ledger_entries.list_all() == entries
            assert uow.settlements.list_all() == settlements
            assert uow.contracts.list_all() == contracts

    def test_list_all_of_an_empty_repository_is_empty(self, uow: UnitOfWork) -> None:
        # Act / Assert
        with uow:
            assert uow.ledger_entries.list_all() == ()
            assert uow.settlements.list_all() == ()
            assert uow.contracts.list_all() == ()

    # ------------------------------------------------------------------ unit of work

    def test_rn21_writes_are_visible_inside_the_same_unit_of_work(self, uow: UnitOfWork) -> None:
        # Act / Assert
        with uow:
            uow.ledger_entries.add(_LEDGER_ENTRY)
            uow.settlements.add(_SETTLEMENT)
            uow.contracts.add(make_contract())
            assert uow.ledger_entries.list_all() == (_LEDGER_ENTRY,)
            assert uow.settlements.list_all() == (_SETTLEMENT,)
            assert uow.contracts.list_all() == (make_contract(),)

    def test_rn21_leaving_without_commit_discards_every_write(self, uow: UnitOfWork) -> None:
        # Arrange
        with uow:
            uow.ledger_entries.add(_LEDGER_ENTRY)
            uow.settlements.add(_SETTLEMENT)
            uow.contracts.add(make_contract())
        # Act / Assert
        with uow:
            assert uow.ledger_entries.list_all() == ()
            assert uow.settlements.list_all() == ()
            assert uow.contracts.list_all() == ()

    def test_rn21_exception_discards_every_write_and_propagates(self, uow: UnitOfWork) -> None:
        # Act
        with pytest.raises(_AbortError):
            _write_one_of_each_then_abort(uow)
        # Assert
        with uow:
            assert uow.ledger_entries.list_all() == ()
            assert uow.settlements.list_all() == ()
            assert uow.contracts.list_all() == ()

    def test_rn21_exception_after_commit_keeps_only_what_was_committed(
        self, uow: UnitOfWork
    ) -> None:
        # Arrange
        second = make_ledger_entry(transaction_id="TX-2")
        # Act
        with pytest.raises(_AbortError):
            _commit_then_write_then_abort(uow, _LEDGER_ENTRY, second)
        # Assert
        assert _stored_ledger_entries(uow) == (_LEDGER_ENTRY,)

    def test_rn21_conflict_in_the_middle_of_a_batch_rejects_the_whole_batch(
        self, uow: UnitOfWork
    ) -> None:
        # Arrange
        _commit_ledger_entries(uow, _LEDGER_ENTRY)
        # Act
        with pytest.raises(ConflictingRecordError):
            _commit_batch_with_conflict_in_the_middle(uow)
        # Assert
        assert _stored_ledger_entries(uow) == (_LEDGER_ENTRY,)
        assert _stored_settlements(uow) == ()

    @pytest.mark.parametrize("operation", _OPERATIONS_OUTSIDE_THE_BLOCK)
    def test_unit_of_work_is_unusable_before_entering(
        self, uow: UnitOfWork, operation: Callable[[UnitOfWork], object]
    ) -> None:
        # Act / Assert
        with pytest.raises(RuntimeError, match="outside its with block"):
            operation(uow)

    @pytest.mark.parametrize("operation", _OPERATIONS_OUTSIDE_THE_BLOCK)
    def test_unit_of_work_is_unusable_after_leaving(
        self, uow: UnitOfWork, operation: Callable[[UnitOfWork], object]
    ) -> None:
        # Arrange
        with uow:
            pass
        # Act / Assert
        with pytest.raises(RuntimeError, match="outside its with block"):
            operation(uow)

    @pytest.mark.parametrize(
        ("repository_of", "use"),
        [
            pytest.param(_ledger_entries_of, _add_ledger_entry_to, id="ledger-entries"),
            pytest.param(_settlements_of, _add_settlement_to, id="settlements"),
            pytest.param(_contracts_of, _add_contract_to, id="contracts"),
            pytest.param(_batches_of, _add_batch_to, id="batches-add"),
            pytest.param(_batches_of, _find_batch_in, id="batches-find"),
        ],
    )
    def test_repository_reference_kept_after_leaving_is_unusable(
        self,
        uow: UnitOfWork,
        repository_of: Callable[[UnitOfWork], object],
        use: Callable[[object], object],
    ) -> None:
        # Arrange
        with uow:
            repository = repository_of(uow)
        # Act / Assert
        with pytest.raises(RuntimeError, match="outside its with block"):
            use(repository)
        assert _stored_ledger_entries(uow) == ()

    def test_nested_with_on_the_same_unit_of_work_is_rejected(self, uow: UnitOfWork) -> None:
        # Act / Assert: the outer transaction survives the rejected nested one
        with uow:
            with pytest.raises(RuntimeError, match="already active"):
                _enter(uow)
            uow.ledger_entries.add(_LEDGER_ENTRY)
            uow.commit()
        assert _stored_ledger_entries(uow) == (_LEDGER_ENTRY,)


# ---------------------------------------------------------------------- idempotency (RN-22)

_ROUTE = "POST /batches"
_OTHER_ROUTE = "POST /contracts"
_KEY = "key-1"
_REQUEST_HASH = "0f" * 32
_OTHER_REQUEST_HASH = "a1" * 32
_RESPONSE = StoredResponse(status_code=201, media_type="application/json", body=b'{"ok":true}')
_PENDING = IdempotencyRecord(_ROUTE, _KEY, _REQUEST_HASH, response=None)
_COMPLETED = IdempotencyRecord(_ROUTE, _KEY, _REQUEST_HASH, response=_RESPONSE)


def _commit_completed_key(
    uow: UnitOfWork, route: str = _ROUTE, response: StoredResponse = _RESPONSE
) -> None:
    with uow:
        assert uow.idempotency_keys.claim(route, _KEY, _REQUEST_HASH)
        uow.idempotency_keys.complete(route, _KEY, response)
        uow.commit()


def _stored_key(uow: UnitOfWork, route: str = _ROUTE) -> IdempotencyRecord | None:
    with uow:
        return uow.idempotency_keys.find(route, _KEY)


def _claim_via(uow: UnitOfWork) -> None:
    uow.idempotency_keys.claim(_ROUTE, _KEY, _REQUEST_HASH)


def _find_key_via(uow: UnitOfWork) -> None:
    uow.idempotency_keys.find(_ROUTE, _KEY)


def _complete_via(uow: UnitOfWork) -> None:
    uow.idempotency_keys.complete(_ROUTE, _KEY, _RESPONSE)


def _savepoint_via(uow: UnitOfWork) -> None:
    with uow.savepoint():
        pass


def _idempotency_keys_of(uow: UnitOfWork) -> IdempotencyKeyRepository:
    return uow.idempotency_keys


def _claim_in(repository: object) -> None:
    cast(IdempotencyKeyRepository, repository).claim(_ROUTE, _KEY, _REQUEST_HASH)


def _find_key_in(repository: object) -> None:
    cast(IdempotencyKeyRepository, repository).find(_ROUTE, _KEY)


def _complete_in(repository: object) -> None:
    cast(IdempotencyKeyRepository, repository).complete(_ROUTE, _KEY, _RESPONSE)


def _write_in_a_savepoint_then_abort(uow: UnitOfWork) -> None:
    with uow.savepoint():
        uow.ledger_entries.add(make_ledger_entry(transaction_id="TX-2"))
        uow.settlements.add(_SETTLEMENT)
        uow.contracts.add(make_contract())
        uow.batches.add(_BATCH)
        raise _AbortError


def _conflict_in_a_savepoint(uow: UnitOfWork) -> None:
    with uow.savepoint():
        uow.batches.add(_BATCH)
        uow.ledger_entries.add(make_ledger_entry(transaction_id="TX-2"))
        uow.ledger_entries.add(make_ledger_entry(gross_amount=brl("1.00")))


def _claim_in_a_savepoint_then_abort(uow: UnitOfWork) -> None:
    with uow.savepoint():
        uow.idempotency_keys.claim(_ROUTE, _KEY, _REQUEST_HASH)
        raise _AbortError


class IdempotencyContract:
    """RN-22 behavior of `UnitOfWork.idempotency_keys` and `UnitOfWork.savepoint`.

    Mixed into the same ``Test*`` classes as `UnitOfWorkContract`, with the same ``uow``
    fixture.
    """

    def test_rn22_claimed_key_is_pending_inside_its_transaction(self, uow: UnitOfWork) -> None:
        # Act / Assert
        with uow:
            assert uow.idempotency_keys.claim(_ROUTE, _KEY, _REQUEST_HASH) is True
            assert uow.idempotency_keys.find(_ROUTE, _KEY) == _PENDING

    def test_rn22_completed_key_is_stored_with_its_response(self, uow: UnitOfWork) -> None:
        # Act
        _commit_completed_key(uow)
        # Assert
        assert _stored_key(uow) == _COMPLETED

    @pytest.mark.parametrize(
        "response",
        [
            pytest.param(StoredResponse(200, "application/json", b"{}"), id="200"),
            pytest.param(StoredResponse(201, "application/json", b"{}"), id="201"),
            pytest.param(
                StoredResponse(409, "application/problem+json", b'{"status":409}'), id="409"
            ),
            # Bytes that are not UTF-8 come back untouched: the body is stored as is.
            pytest.param(StoredResponse(201, "application/json", b"\x00\xff\r\n"), id="bytes"),
        ],
    )
    def test_rn22_every_stored_response_comes_back_unchanged(
        self, uow: UnitOfWork, response: StoredResponse
    ) -> None:
        # Act
        _commit_completed_key(uow, response=response)
        # Assert
        assert _stored_key(uow) == IdempotencyRecord(_ROUTE, _KEY, _REQUEST_HASH, response)

    def test_rn22_key_already_committed_is_not_claimed_again_nor_overwritten(
        self, uow: UnitOfWork
    ) -> None:
        # Arrange
        _commit_completed_key(uow)
        # Act: another request hash, as a reused key would have
        with uow:
            claimed = uow.idempotency_keys.claim(_ROUTE, _KEY, _OTHER_REQUEST_HASH)
            uow.commit()
        # Assert
        assert claimed is False
        assert _stored_key(uow) == _COMPLETED

    def test_rn22_key_claimed_in_the_same_transaction_is_not_claimed_again(
        self, uow: UnitOfWork
    ) -> None:
        # Act / Assert
        with uow:
            assert uow.idempotency_keys.claim(_ROUTE, _KEY, _REQUEST_HASH) is True
            assert uow.idempotency_keys.claim(_ROUTE, _KEY, _OTHER_REQUEST_HASH) is False
            assert uow.idempotency_keys.find(_ROUTE, _KEY) == _PENDING

    def test_rn22_same_key_on_another_route_is_another_entry(self, uow: UnitOfWork) -> None:
        # Arrange
        _commit_completed_key(uow, route=_ROUTE)
        other = StoredResponse(201, "application/json", b"[]")
        # Act
        _commit_completed_key(uow, route=_OTHER_ROUTE, response=other)
        # Assert
        assert _stored_key(uow, _ROUTE) == _COMPLETED
        assert _stored_key(uow, _OTHER_ROUTE) == IdempotencyRecord(
            _OTHER_ROUTE, _KEY, _REQUEST_HASH, other
        )

    def test_rn22_unknown_key_is_not_found(self, uow: UnitOfWork) -> None:
        # Arrange
        _commit_completed_key(uow, route=_OTHER_ROUTE)
        # Act / Assert
        assert _stored_key(uow, _ROUTE) is None

    def test_rn22_claim_without_commit_is_discarded(self, uow: UnitOfWork) -> None:
        # Arrange
        with uow:
            uow.idempotency_keys.claim(_ROUTE, _KEY, _REQUEST_HASH)
            uow.idempotency_keys.complete(_ROUTE, _KEY, _RESPONSE)
        # Act / Assert
        assert _stored_key(uow) is None

    def test_rn22_complete_without_a_pending_claim_is_an_error(self, uow: UnitOfWork) -> None:
        # Act / Assert
        with uow, pytest.raises(RuntimeError, match="no pending idempotency key"):
            uow.idempotency_keys.complete(_ROUTE, _KEY, _RESPONSE)

    def test_rn22_completed_key_cannot_be_completed_again(self, uow: UnitOfWork) -> None:
        # Arrange
        _commit_completed_key(uow)
        other = StoredResponse(200, "application/json", b"{}")
        # Act / Assert
        with uow, pytest.raises(RuntimeError, match="no pending idempotency key"):
            uow.idempotency_keys.complete(_ROUTE, _KEY, other)
        assert _stored_key(uow) == _COMPLETED

    @pytest.mark.parametrize(
        "operation",
        [
            pytest.param(_claim_via, id="claim"),
            pytest.param(_find_key_via, id="find"),
            pytest.param(_complete_via, id="complete"),
            pytest.param(_savepoint_via, id="savepoint"),
        ],
    )
    def test_rn22_idempotency_keys_and_savepoint_are_unusable_outside_the_block(
        self, uow: UnitOfWork, operation: Callable[[UnitOfWork], object]
    ) -> None:
        # Arrange
        with uow:
            pass
        # Act / Assert
        with pytest.raises(RuntimeError, match="outside its with block"):
            operation(uow)

    @pytest.mark.parametrize(
        "use",
        [
            pytest.param(_claim_in, id="claim"),
            pytest.param(_find_key_in, id="find"),
            pytest.param(_complete_in, id="complete"),
        ],
    )
    def test_rn22_idempotency_repository_kept_after_leaving_is_unusable(
        self, uow: UnitOfWork, use: Callable[[object], object]
    ) -> None:
        # Arrange
        with uow:
            repository = _idempotency_keys_of(uow)
        # Act / Assert
        with pytest.raises(RuntimeError, match="outside its with block"):
            use(repository)

    # ------------------------------------------------------------------ savepoint

    def test_rn22_savepoint_without_error_keeps_its_writes(self, uow: UnitOfWork) -> None:
        # Act
        with uow:
            with uow.savepoint():
                uow.ledger_entries.add(_LEDGER_ENTRY)
                uow.batches.add(_BATCH)
            uow.commit()
        # Assert
        assert _stored_ledger_entries(uow) == (_LEDGER_ENTRY,)
        assert _stored_batch(uow, _BATCH.content_hash) == _BATCH

    def test_rn22_savepoint_error_undoes_only_its_writes_and_propagates(
        self, uow: UnitOfWork
    ) -> None:
        # Act: written before the savepoint, then four kinds of writes inside it
        with uow:
            uow.ledger_entries.add(_LEDGER_ENTRY)
            with pytest.raises(_AbortError):
                _write_in_a_savepoint_then_abort(uow)
            # Assert: the transaction goes on, seeing only what came before the savepoint
            assert uow.ledger_entries.list_all() == (_LEDGER_ENTRY,)
            assert uow.settlements.list_all() == ()
            assert uow.contracts.list_all() == ()
            assert uow.batches.find_by_hash(_BATCH.content_hash) is None
            uow.commit()
        assert _stored_ledger_entries(uow) == (_LEDGER_ENTRY,)
        assert _stored_batch(uow, _BATCH.content_hash) is None

    def test_rn21_rn22_conflict_in_a_savepoint_keeps_the_key_claimed_before_it(
        self, uow: UnitOfWork
    ) -> None:
        # Arrange: what RN-22 does for a 409 of ConflictingRecordError
        conflict = StoredResponse(409, "application/problem+json", b'{"status":409}')
        _commit_ledger_entries(uow, _LEDGER_ENTRY)
        # Act
        with uow:
            uow.idempotency_keys.claim(_ROUTE, _KEY, _REQUEST_HASH)
            with pytest.raises(ConflictingRecordError):
                _conflict_in_a_savepoint(uow)
            uow.idempotency_keys.complete(_ROUTE, _KEY, conflict)
            uow.commit()
        # Assert: the batch is rolled back as a whole, the key is stored with the 409
        assert _stored_ledger_entries(uow) == (_LEDGER_ENTRY,)
        assert _stored_batch(uow, _BATCH.content_hash) is None
        assert _stored_key(uow) == IdempotencyRecord(_ROUTE, _KEY, _REQUEST_HASH, conflict)

    def test_rn22_claim_inside_a_failed_savepoint_is_undone(self, uow: UnitOfWork) -> None:
        # Act
        with uow:
            with pytest.raises(_AbortError):
                _claim_in_a_savepoint_then_abort(uow)
            assert uow.idempotency_keys.find(_ROUTE, _KEY) is None
            uow.commit()
        # Assert
        assert _stored_key(uow) is None


# ---------------------------------------------------------------------- results (RN-30)

_KEY_A = MatchKey("ACQUIRER_A", "TX-1")
_FIRST_RESULT = make_stored_result(
    result_id=UUID(int=1, version=4),
    key=_KEY_A,
    status=ReconciliationStatus.PENDENTE,
    discrepancies=(),
    previous_result_id=None,
)
_SECOND_RESULT = make_stored_result(
    result_id=UUID(int=2, version=4),
    key=_KEY_A,
    status=ReconciliationStatus.DIVERGENTE,
    discrepancies=(DiscrepancyType.VALOR, DiscrepancyType.PRAZO, DiscrepancyType.MOEDA),
    reference_date=date(2026, 3, 21),
    previous_result_id=_FIRST_RESULT.result_id,
)
_THIRD_RESULT = make_stored_result(
    result_id=UUID(int=3, version=4),
    key=_KEY_A,
    status=ReconciliationStatus.CONCILIADO,
    discrepancies=(),
    previous_result_id=_SECOND_RESULT.result_id,
)
# Same transaction_id, another source: another key, with its own history.
_OTHER_KEY_RESULT = make_stored_result(
    result_id=UUID(int=4, version=4),
    key=MatchKey("ACQUIRER_B", "TX-1"),
    status=ReconciliationStatus.DUPLICADO,
    discrepancies=(DiscrepancyType.DUPLICIDADE,),
    previous_result_id=None,
)


def _commit_results(uow: UnitOfWork, *results: StoredReconciliationResult) -> None:
    with uow:
        for result in results:
            uow.reconciliation_results.add(result)
        uow.commit()


def _stored_results(uow: UnitOfWork) -> tuple[StoredReconciliationResult, ...]:
    with uow:
        return uow.reconciliation_results.list_all()


def _current_result(uow: UnitOfWork, key: MatchKey) -> StoredReconciliationResult | None:
    with uow:
        return uow.reconciliation_results.current(key)


def _add_result_via(uow: UnitOfWork) -> None:
    uow.reconciliation_results.add(_FIRST_RESULT)


def _current_result_via(uow: UnitOfWork) -> None:
    uow.reconciliation_results.current(_KEY_A)


def _list_results_via(uow: UnitOfWork) -> None:
    uow.reconciliation_results.list_all()


def _find_result_via(uow: UnitOfWork) -> None:
    uow.reconciliation_results.find_by_id(_FIRST_RESULT.result_id)


def _results_of(uow: UnitOfWork) -> ReconciliationResultRepository:
    return uow.reconciliation_results


def _add_result_in(repository: object) -> None:
    cast(ReconciliationResultRepository, repository).add(_FIRST_RESULT)


def _current_result_in(repository: object) -> None:
    cast(ReconciliationResultRepository, repository).current(_KEY_A)


def _find_result_in(repository: object) -> None:
    cast(ReconciliationResultRepository, repository).find_by_id(_FIRST_RESULT.result_id)


def _add_result_in_a_savepoint_then_abort(uow: UnitOfWork) -> None:
    with uow.savepoint():
        uow.reconciliation_results.add(_SECOND_RESULT)
        raise _AbortError


class ReconciliationResultContract:
    """RN-30 behavior of `UnitOfWork.reconciliation_results`: linear, append-only history.

    Mixed into the same ``Test*`` classes as `UnitOfWorkContract`, with the same ``uow``
    fixture.
    """

    def test_rn30_first_result_of_a_key_is_stored_and_current(self, uow: UnitOfWork) -> None:
        # Act
        _commit_results(uow, _FIRST_RESULT)
        # Assert
        assert _stored_results(uow) == (_FIRST_RESULT,)
        assert _current_result(uow, _KEY_A) == _FIRST_RESULT

    def test_rn30_new_result_becomes_current_and_the_previous_is_preserved(
        self, uow: UnitOfWork
    ) -> None:
        # Arrange
        _commit_results(uow, _FIRST_RESULT)
        # Act
        _commit_results(uow, _SECOND_RESULT)
        _commit_results(uow, _THIRD_RESULT)
        # Assert: every row is kept unchanged; the most recent one is current
        assert _stored_results(uow) == (_FIRST_RESULT, _SECOND_RESULT, _THIRD_RESULT)
        assert _current_result(uow, _KEY_A) == _THIRD_RESULT

    def test_rn30_history_written_in_one_transaction_is_kept_in_order(
        self, uow: UnitOfWork
    ) -> None:
        # Act
        _commit_results(uow, _FIRST_RESULT, _SECOND_RESULT)
        # Assert
        assert _stored_results(uow) == (_FIRST_RESULT, _SECOND_RESULT)
        assert _current_result(uow, _KEY_A) == _SECOND_RESULT

    def test_rn30_each_key_has_its_own_current_result(self, uow: UnitOfWork) -> None:
        # Act
        _commit_results(uow, _FIRST_RESULT, _OTHER_KEY_RESULT, _SECOND_RESULT)
        # Assert
        assert _current_result(uow, _KEY_A) == _SECOND_RESULT
        assert _current_result(uow, _OTHER_KEY_RESULT.key) == _OTHER_KEY_RESULT
        assert _stored_results(uow) == (_FIRST_RESULT, _OTHER_KEY_RESULT, _SECOND_RESULT)

    def test_rn30_key_without_results_has_no_current_result(self, uow: UnitOfWork) -> None:
        # Arrange
        _commit_results(uow, _OTHER_KEY_RESULT)
        # Act / Assert
        assert _current_result(uow, _KEY_A) is None
        assert _current_result(uow, MatchKey("ACQUIRER_B", "TX-2")) is None

    @pytest.mark.parametrize(
        "stale",
        [
            pytest.param(
                make_stored_result(result_id=UUID(int=9, version=4), key=_KEY_A),
                id="first-again",
            ),
            pytest.param(
                make_stored_result(
                    result_id=UUID(int=9, version=4),
                    key=_KEY_A,
                    previous_result_id=_FIRST_RESULT.result_id,
                ),
                id="older-than-current",
            ),
            pytest.param(
                make_stored_result(
                    result_id=UUID(int=9, version=4),
                    key=_KEY_A,
                    previous_result_id=UUID(int=77, version=4),
                ),
                id="unknown-previous",
            ),
            pytest.param(
                make_stored_result(
                    result_id=UUID(int=9, version=4),
                    key=_KEY_A,
                    previous_result_id=_OTHER_KEY_RESULT.result_id,
                ),
                id="previous-of-another-key",
            ),
        ],
    )
    def test_rn30_result_not_pointing_to_the_current_one_is_rejected(
        self, uow: UnitOfWork, stale: StoredReconciliationResult
    ) -> None:
        # Arrange
        _commit_results(uow, _FIRST_RESULT, _SECOND_RESULT, _OTHER_KEY_RESULT)
        # Act / Assert
        with pytest.raises(StaleReconciliationResultError, match="ACQUIRER_A"):
            _commit_results(uow, stale)
        assert _stored_results(uow) == (_FIRST_RESULT, _SECOND_RESULT, _OTHER_KEY_RESULT)
        assert _current_result(uow, _KEY_A) == _SECOND_RESULT

    def test_rn30_first_result_pointing_to_a_previous_one_is_rejected(
        self, uow: UnitOfWork
    ) -> None:
        # Act / Assert: the key has no result yet, so there is nothing to point to
        with pytest.raises(StaleReconciliationResultError):
            _commit_results(uow, _SECOND_RESULT)
        assert _stored_results(uow) == ()

    def test_rn30_result_is_found_by_its_id_current_or_not(self, uow: UnitOfWork) -> None:
        # Arrange
        _commit_results(uow, _FIRST_RESULT, _OTHER_KEY_RESULT, _SECOND_RESULT)
        # Act / Assert: an older result of the key is still found, unchanged
        with uow:
            assert uow.reconciliation_results.find_by_id(_FIRST_RESULT.result_id) == _FIRST_RESULT
            assert uow.reconciliation_results.find_by_id(_SECOND_RESULT.result_id) == _SECOND_RESULT
            assert (
                uow.reconciliation_results.find_by_id(_OTHER_KEY_RESULT.result_id)
                == _OTHER_KEY_RESULT
            )

    def test_rn30_unknown_result_id_is_not_found(self, uow: UnitOfWork) -> None:
        # Arrange
        _commit_results(uow, _FIRST_RESULT)
        # Act / Assert
        with uow:
            assert uow.reconciliation_results.find_by_id(UUID(int=77, version=4)) is None

    def test_rn30_result_added_in_the_transaction_is_found_by_its_id_only_inside_it(
        self, uow: UnitOfWork
    ) -> None:
        # Act / Assert
        with uow:
            uow.reconciliation_results.add(_FIRST_RESULT)
            assert uow.reconciliation_results.find_by_id(_FIRST_RESULT.result_id) == _FIRST_RESULT
        with uow:
            assert uow.reconciliation_results.find_by_id(_FIRST_RESULT.result_id) is None

    def test_rn30_results_without_commit_are_discarded(self, uow: UnitOfWork) -> None:
        # Arrange
        with uow:
            uow.reconciliation_results.add(_FIRST_RESULT)
            assert uow.reconciliation_results.current(_KEY_A) == _FIRST_RESULT
        # Act / Assert
        assert _stored_results(uow) == ()

    def test_rn30_savepoint_error_undoes_its_results(self, uow: UnitOfWork) -> None:
        # Act
        with uow:
            uow.reconciliation_results.add(_FIRST_RESULT)
            with pytest.raises(_AbortError):
                _add_result_in_a_savepoint_then_abort(uow)
            assert uow.reconciliation_results.current(_KEY_A) == _FIRST_RESULT
            uow.commit()
        # Assert
        assert _stored_results(uow) == (_FIRST_RESULT,)

    @pytest.mark.parametrize(
        "operation",
        [
            pytest.param(_add_result_via, id="add"),
            pytest.param(_current_result_via, id="current"),
            pytest.param(_list_results_via, id="list-all"),
            pytest.param(_find_result_via, id="find-by-id"),
        ],
    )
    def test_rn30_results_are_unusable_outside_the_block(
        self, uow: UnitOfWork, operation: Callable[[UnitOfWork], object]
    ) -> None:
        # Arrange
        with uow:
            pass
        # Act / Assert
        with pytest.raises(RuntimeError, match="outside its with block"):
            operation(uow)

    @pytest.mark.parametrize(
        "use",
        [
            pytest.param(_add_result_in, id="add"),
            pytest.param(_current_result_in, id="current"),
            pytest.param(_find_result_in, id="find-by-id"),
        ],
    )
    def test_rn30_results_repository_kept_after_leaving_is_unusable(
        self, uow: UnitOfWork, use: Callable[[object], object]
    ) -> None:
        # Arrange
        with uow:
            repository = _results_of(uow)
        # Act / Assert
        with pytest.raises(RuntimeError, match="outside its with block"):
            use(repository)


# ---------------------------------------------------------------------- audit (RN-31 to RN-33)

_FIRST_EVENT = make_audit_event(
    event_id=UUID(int=11, version=4),
    previous_state=None,
    new_state=ReconciliationStatus.PENDENTE,
    occurred_at=datetime(2026, 11, 30, 12, 34, 56, 123456, tzinfo=UTC),
    previous_hash=GENESIS_HASH,
    hash="1f" * 32,
)
_SECOND_EVENT = make_audit_event(
    event_id=UUID(int=12, version=4),
    event_type=AuditEventType.ESTORNO,
    previous_state=ReconciliationStatus.CONCILIADO,
    new_state=ReconciliationStatus.PENDENTE,
    reason='estorno: cobrança "indevida" — ação manual\n2ª linha \U0001f642',
    author="analista.financeiro",
    occurred_at=datetime(2026, 12, 1, 0, 0, 0, 1, tzinfo=UTC),
    correlation_id=UUID(int=55, version=4),
    previous_hash="1f" * 32,
    hash="2e" * 32,
)


def _commit_events(uow: UnitOfWork, *events: AuditEvent) -> None:
    with uow:
        for event in events:
            uow.audit_events.last_for_append()
            uow.audit_events.add(event)
        uow.commit()


def _stored_events(uow: UnitOfWork) -> tuple[AuditEvent, ...]:
    with uow:
        return uow.audit_events.list_all()


def _add_event_via(uow: UnitOfWork) -> None:
    uow.audit_events.add(_FIRST_EVENT)


def _last_event_via(uow: UnitOfWork) -> None:
    uow.audit_events.last_for_append()


def _list_events_via(uow: UnitOfWork) -> None:
    uow.audit_events.list_all()


def _list_events_for_verification_via(uow: UnitOfWork) -> None:
    uow.audit_events.list_for_verification()


def _events_of(uow: UnitOfWork) -> AuditEventRepository:
    return uow.audit_events


def _add_event_in(repository: object) -> None:
    cast(AuditEventRepository, repository).add(_FIRST_EVENT)


def _last_event_in(repository: object) -> None:
    cast(AuditEventRepository, repository).last_for_append()


def _list_events_for_verification_in(repository: object) -> None:
    cast(AuditEventRepository, repository).list_for_verification()


def _add_event_in_a_savepoint_then_abort(uow: UnitOfWork) -> None:
    with uow.savepoint():
        uow.audit_events.add(_SECOND_EVENT)
        raise _AbortError


def _public_data_methods(repository: object) -> set[str]:
    """Public methods of an implementation; `close` is the unit of work's lifecycle hook."""
    return {
        name
        for name in dir(repository)
        if not name.startswith("_") and callable(getattr(repository, name))
    } - {"close"}


def _run_lock_of(uow: UnitOfWork) -> ReconciliationRunLock:
    return uow.reconciliation_run_lock


class AuditEventContract:
    """RN-31 to RN-33 behavior of `UnitOfWork.audit_events`: insertion and reading only.

    Mixed into the same ``Test*`` classes as `UnitOfWorkContract`, with the same ``uow``
    fixture.
    """

    def test_rn33_empty_trail_has_no_last_event(self, uow: UnitOfWork) -> None:
        # Act / Assert
        with uow:
            assert uow.audit_events.last_for_append() is None
            assert uow.audit_events.list_all() == ()

    def test_rn31_events_are_stored_unchanged_in_insertion_order(self, uow: UnitOfWork) -> None:
        # Act
        _commit_events(uow, _FIRST_EVENT, _SECOND_EVENT)
        # Assert: every field round-trips (UTC microseconds, nulls, Unicode reason)
        assert _stored_events(uow) == (_FIRST_EVENT, _SECOND_EVENT)

    def test_rn33_events_for_verification_are_every_event_in_insertion_order(
        self, uow: UnitOfWork
    ) -> None:
        # Arrange
        _commit_events(uow, _FIRST_EVENT, _SECOND_EVENT)
        # Act / Assert: valid rows are read as the same events as `list_all`
        with uow:
            assert uow.audit_events.list_for_verification() == (_FIRST_EVENT, _SECOND_EVENT)
            assert uow.audit_events.list_for_verification() == uow.audit_events.list_all()

    def test_rn33_empty_trail_has_no_event_for_verification(self, uow: UnitOfWork) -> None:
        # Act / Assert
        with uow:
            assert uow.audit_events.list_for_verification() == ()

    def test_rn33_last_event_is_the_most_recently_inserted(self, uow: UnitOfWork) -> None:
        # Arrange
        _commit_events(uow, _FIRST_EVENT)
        # Act / Assert
        with uow:
            assert uow.audit_events.last_for_append() == _FIRST_EVENT
            uow.audit_events.add(_SECOND_EVENT)
            assert uow.audit_events.last_for_append() == _SECOND_EVENT

    def test_rn31_events_without_commit_are_discarded(self, uow: UnitOfWork) -> None:
        # Arrange
        with uow:
            uow.audit_events.last_for_append()
            uow.audit_events.add(_FIRST_EVENT)
        # Act / Assert
        assert _stored_events(uow) == ()

    def test_rn31_savepoint_error_undoes_its_events(self, uow: UnitOfWork) -> None:
        # Act
        with uow:
            uow.audit_events.add(_FIRST_EVENT)
            with pytest.raises(_AbortError):
                _add_event_in_a_savepoint_then_abort(uow)
            assert uow.audit_events.last_for_append() == _FIRST_EVENT
            uow.commit()
        # Assert
        assert _stored_events(uow) == (_FIRST_EVENT,)

    @pytest.mark.parametrize(
        "operation",
        [
            pytest.param(_add_event_via, id="add"),
            pytest.param(_last_event_via, id="last-for-append"),
            pytest.param(_list_events_via, id="list-all"),
            pytest.param(_list_events_for_verification_via, id="list-for-verification"),
        ],
    )
    def test_rn32_events_are_unusable_outside_the_block(
        self, uow: UnitOfWork, operation: Callable[[UnitOfWork], object]
    ) -> None:
        # Arrange
        with uow:
            pass
        # Act / Assert
        with pytest.raises(RuntimeError, match="outside its with block"):
            operation(uow)

    @pytest.mark.parametrize(
        "use",
        [
            pytest.param(_add_event_in, id="add"),
            pytest.param(_last_event_in, id="last"),
            pytest.param(_list_events_for_verification_in, id="list-for-verification"),
        ],
    )
    def test_rn32_events_repository_kept_after_leaving_is_unusable(
        self, uow: UnitOfWork, use: Callable[[object], object]
    ) -> None:
        # Arrange
        with uow:
            repository = _events_of(uow)
        # Act / Assert
        with pytest.raises(RuntimeError, match="outside its with block"):
            use(repository)

    @pytest.mark.parametrize(
        ("repository_of", "methods"),
        [
            pytest.param(
                _events_of,
                {"add", "last_for_append", "list_all", "list_for_verification"},
                id="events",
            ),
            pytest.param(_results_of, {"add", "current", "find_by_id", "list_all"}, id="results"),
            pytest.param(_run_lock_of, {"acquire"}, id="run-lock"),
        ],
    )
    def test_rn32_append_only_implementations_expose_only_insert_and_read(
        self,
        uow: UnitOfWork,
        repository_of: Callable[[UnitOfWork], object],
        methods: set[str],
    ) -> None:
        # Act
        with uow:
            public = _public_data_methods(repository_of(uow))
        # Assert
        assert public == methods


# ---------------------------------------------------------------------- run lock (RN-23)


def _acquire_run_lock_via(uow: UnitOfWork) -> None:
    uow.reconciliation_run_lock.acquire()


def _acquire_run_lock_in(repository: object) -> None:
    cast(ReconciliationRunLock, repository).acquire()


class ReconciliationRunLockContract:
    """RN-23 behavior of `UnitOfWork.reconciliation_run_lock`: a lock without data.

    Only what a single transaction can observe; the waiting of a concurrent run is tested
    against PostgreSQL. Mixed into the same ``Test*`` classes as `UnitOfWorkContract`.
    """

    def test_rn23_run_lock_is_reentrant_inside_one_transaction_and_writes_nothing(
        self, uow: UnitOfWork
    ) -> None:
        # Act: taken twice by the same transaction, which then goes on and commits
        with uow:
            uow.reconciliation_run_lock.acquire()
            uow.reconciliation_run_lock.acquire()
            uow.ledger_entries.add(_LEDGER_ENTRY)
            uow.commit()
        # Assert
        assert _stored_ledger_entries(uow) == (_LEDGER_ENTRY,)
        assert _stored_results(uow) == ()
        assert _stored_events(uow) == ()

    def test_rn23_run_lock_is_released_with_the_transaction(self, uow: UnitOfWork) -> None:
        # Arrange
        with uow:
            uow.reconciliation_run_lock.acquire()
        # Act / Assert: the next transaction takes it again without waiting
        with uow:
            uow.reconciliation_run_lock.acquire()
            uow.commit()

    def test_rn23_run_lock_is_unusable_outside_the_block(self, uow: UnitOfWork) -> None:
        # Arrange
        with uow:
            pass
        # Act / Assert
        with pytest.raises(RuntimeError, match="outside its with block"):
            _acquire_run_lock_via(uow)

    def test_rn23_run_lock_kept_after_leaving_is_unusable(self, uow: UnitOfWork) -> None:
        # Arrange
        with uow:
            lock = _run_lock_of(uow)
        # Act / Assert
        with pytest.raises(RuntimeError, match="outside its with block"):
            _acquire_run_lock_in(lock)
