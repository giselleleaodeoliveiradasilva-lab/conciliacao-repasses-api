"""The in-memory fakes honor the `UnitOfWork` contract (RN-16, RN-21)."""

import pytest

from conciliacao.application.ports import UnitOfWork
from tests.contracts.unit_of_work_contract import UnitOfWorkContract
from tests.fakes.unit_of_work import FakeUnitOfWork


class TestFakeUnitOfWork(UnitOfWorkContract):
    @pytest.fixture
    def uow(self) -> UnitOfWork:
        return FakeUnitOfWork()
