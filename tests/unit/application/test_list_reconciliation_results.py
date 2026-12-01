"""Use case `ListReconciliationResults` with in-memory fakes (RN-16, RN-30).

Only the current result of each key is returned (the most recent one, in insertion order);
the older results of the history stay stored but are not listed. The order is the key order
(RN-16), whatever the insertion order.
"""

from datetime import date
from uuid import UUID

from conciliacao.application.reconciliation import ListReconciliationResults
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus
from conciliacao.domain.stored_result import StoredReconciliationResult
from tests.builders import make_stored_result
from tests.fakes.unit_of_work import FakeUnitOfWork

_KEY_B1 = MatchKey("B", "TX-1")
_KEY_A2 = MatchKey("A", "TX-2")
_KEY_A10 = MatchKey("A", "TX-10")


def _id(n: int) -> UUID:
    return UUID(int=n, version=4)


def _store(uow: FakeUnitOfWork, *results: StoredReconciliationResult) -> None:
    with uow:
        for result in results:
            uow.reconciliation_results.add(result)
        uow.commit()


def test_rn30_empty_repository_lists_nothing() -> None:
    # Act
    listed = ListReconciliationResults(FakeUnitOfWork()).execute()
    # Assert
    assert listed == ()


def test_rn30_only_the_current_result_of_each_key_is_listed() -> None:
    # Arrange: key B/TX-1 went PENDENTE -> DIVERGENTE; A/TX-2 has a single result
    uow = FakeUnitOfWork()
    pending = make_stored_result(
        result_id=_id(1), key=_KEY_B1, status=ReconciliationStatus.PENDENTE, discrepancies=()
    )
    single = make_stored_result(
        result_id=_id(2), key=_KEY_A2, status=ReconciliationStatus.CONCILIADO, discrepancies=()
    )
    finalized = make_stored_result(
        result_id=_id(3),
        key=_KEY_B1,
        status=ReconciliationStatus.DIVERGENTE,
        discrepancies=(DiscrepancyType.ORFAO_INTERNO,),
        reference_date=date(2026, 3, 14),
        previous_result_id=_id(1),
    )
    _store(uow, pending, single, finalized)
    # Act
    listed = ListReconciliationResults(uow).execute()
    # Assert: the PENDENTE of B/TX-1 is history, not listed; key order A before B
    assert listed == (single, finalized)


def test_rn16_results_are_listed_in_key_order_whatever_the_insertion_order() -> None:
    # Arrange: inserted B/TX-1, A/TX-2, A/TX-10; string order puts "TX-10" before "TX-2"
    uow = FakeUnitOfWork()
    b1 = make_stored_result(result_id=_id(1), key=_KEY_B1)
    a2 = make_stored_result(result_id=_id(2), key=_KEY_A2)
    a10 = make_stored_result(result_id=_id(3), key=_KEY_A10)
    _store(uow, b1, a2, a10)
    # Act
    listed = ListReconciliationResults(uow).execute()
    # Assert
    assert [result.key for result in listed] == [_KEY_A10, _KEY_A2, _KEY_B1]


def test_rn30_listing_writes_nothing() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    stored = make_stored_result(result_id=_id(1))
    _store(uow, stored)
    # Act
    ListReconciliationResults(uow).execute()
    # Assert: the history is unchanged
    with uow:
        assert uow.reconciliation_results.list_all() == (stored,)
