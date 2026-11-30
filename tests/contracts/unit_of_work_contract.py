"""Contract of the `UnitOfWork` port and its repositories, shared by every implementation.

Subclass `UnitOfWorkContract` in a ``Test*`` class and provide a ``uow`` fixture returning a
fresh, empty `UnitOfWork`. The same object is entered several times: each ``with`` block is
one transaction, and what one block commits must be visible to the next ones.

Rules: RN-21 (uniqueness by business key: identical record is a no-op, different content
raises `ConflictingRecordError`, nothing is overwritten, a batch is atomic), RN-16
(deterministic read order: insertion order), RN-20 (one batch per content hash; a second
batch with the same hash is not stored and the stored one is never overwritten) and RN-22
(one idempotency key per route, claimed then completed in one transaction; savepoints that
undo only their own writes).
"""

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import cast

import pytest

from conciliacao.application.ports import (
    BatchRepository,
    ContractRepository,
    IdempotencyKeyRepository,
    IdempotencyRecord,
    LedgerEntryRepository,
    SettlementRepository,
    StoredResponse,
    UnitOfWork,
)
from conciliacao.domain.batch import Batch, BatchType
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import ConflictingRecordError
from conciliacao.domain.money import Money
from tests.builders import brl, make_contract, make_ledger_entry, make_settlement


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
