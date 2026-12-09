"""Use case `GetReconciliationResult` with in-memory fakes (RN-30; ADR-0018).

Any stored result is returned by its id, current or not: a corrected result stays preserved
and consultable (RN-30). An unknown id raises `ReconciliationResultNotFoundError`.
"""

from uuid import UUID

import pytest

from conciliacao.application.reconciliation import GetReconciliationResult
from conciliacao.domain.errors import ReconciliationResultNotFoundError
from conciliacao.domain.reconciliation import ReconciliationStatus
from conciliacao.domain.stored_result import StoredReconciliationResult
from tests.builders import make_stored_result
from tests.fakes.unit_of_work import FakeUnitOfWork

_ORIGINAL = make_stored_result(result_id=UUID(int=1, version=4))  # DIVERGENTE (VALOR)
_CURRENT = make_stored_result(
    result_id=UUID(int=2, version=4),
    status=ReconciliationStatus.CONCILIADO,
    discrepancies=(),
    previous_result_id=UUID(int=1, version=4),
)


def _store(uow: FakeUnitOfWork, *results: StoredReconciliationResult) -> None:
    with uow:
        for result in results:
            uow.reconciliation_results.add(result)
        uow.commit()


@pytest.mark.parametrize(
    "expected",
    [pytest.param(_CURRENT, id="current"), pytest.param(_ORIGINAL, id="not-current")],
)
def test_rn30_returns_the_result_of_the_id_current_or_not(
    expected: StoredReconciliationResult,
) -> None:
    # Arrange: the original (1) was corrected by the current (2)
    uow = FakeUnitOfWork()
    _store(uow, _ORIGINAL, _CURRENT)
    # Act
    found = GetReconciliationResult(uow).execute(expected.result_id)
    # Assert
    assert found == expected


def test_rn30_unknown_id_raises_not_found() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _store(uow, _ORIGINAL)
    # Act / Assert
    with pytest.raises(ReconciliationResultNotFoundError, match="not found"):
        GetReconciliationResult(uow).execute(UUID(int=77, version=4))


def test_rn32_reading_writes_nothing() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _store(uow, _ORIGINAL)
    # Act
    GetReconciliationResult(uow).execute(_ORIGINAL.result_id)
    # Assert
    with uow:
        assert uow.reconciliation_results.list_all() == (_ORIGINAL,)
        assert uow.audit_events.list_all() == ()
