"""The in-memory fakes honor the `UnitOfWork` contract (RN-16, RN-20, RN-21, RN-22)."""

import pytest

from conciliacao.application.ports import UnitOfWork
from tests.contracts.unit_of_work_contract import IdempotencyContract, UnitOfWorkContract
from tests.fakes.unit_of_work import FakeUnitOfWork


class TestFakeUnitOfWork(UnitOfWorkContract, IdempotencyContract):
    @pytest.fixture
    def uow(self) -> UnitOfWork:
        return FakeUnitOfWork()
