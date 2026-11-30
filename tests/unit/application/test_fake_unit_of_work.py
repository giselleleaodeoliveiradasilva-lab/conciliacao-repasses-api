"""The in-memory fakes honor the `UnitOfWork` contract (RN-16, RN-20 to RN-22, RN-30 to
RN-33)."""

import pytest

from conciliacao.application.ports import UnitOfWork
from tests.contracts.unit_of_work_contract import (
    AuditEventContract,
    IdempotencyContract,
    ReconciliationResultContract,
    UnitOfWorkContract,
)
from tests.fakes.unit_of_work import FakeUnitOfWork


class TestFakeUnitOfWork(
    UnitOfWorkContract, IdempotencyContract, ReconciliationResultContract, AuditEventContract
):
    @pytest.fixture
    def uow(self) -> UnitOfWork:
        return FakeUnitOfWork()
