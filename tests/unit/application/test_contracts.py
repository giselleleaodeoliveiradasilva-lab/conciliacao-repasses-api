"""Use cases `RegisterContract` and `ListContracts` with the fake unit of work (RN-04 to RN-06).

There is no identity rule for contracts: duplicated or overlapping contracts are stored as
given (decisions of increments 3a/4b); choosing among them is RN-06, at reconciliation.
"""

from datetime import date
from decimal import Decimal

import pytest

from conciliacao.application.contracts import ListContracts, RegisterContract
from tests.builders import brl, make_contract
from tests.fakes.unit_of_work import FakeUnitOfWork


def _stored(uow: FakeUnitOfWork) -> tuple[object, ...]:
    with uow:
        return uow.contracts.list_all()


def test_rn06_register_contract_stores_and_commits_it() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    contract = make_contract(fee_rate=Decimal("0.0199"), fixed_fee=brl("0.00"))
    # Act
    result = RegisterContract(uow).execute(contract)
    # Assert: visible in a new transaction, so it was committed
    assert result == contract
    assert _stored(uow) == (contract,)


def test_rn06_duplicated_and_overlapping_contracts_are_all_stored() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    first = make_contract(valid_from=date(2026, 1, 1))
    overlapping = make_contract(valid_from=date(2026, 6, 1), valid_until=date(2026, 12, 31))
    # Act
    RegisterContract(uow).execute(first)
    RegisterContract(uow).execute(first)
    RegisterContract(uow).execute(overlapping)
    # Assert
    assert _stored(uow) == (first, first, overlapping)


def test_rn16_list_contracts_returns_every_contract_in_insertion_order() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    contracts = (
        make_contract(source="ZETA"),
        make_contract(source="ALPHA"),
        make_contract(source="MID"),
    )
    for contract in contracts:
        RegisterContract(uow).execute(contract)
    # Act
    listed = ListContracts(uow).execute()
    # Assert: insertion order, not alphabetical
    assert listed == contracts


def test_rn16_list_contracts_of_an_empty_repository_is_empty() -> None:
    # Act / Assert
    assert ListContracts(FakeUnitOfWork()).execute() == ()


class _FailingCommitUnitOfWork(FakeUnitOfWork):
    def commit(self) -> None:
        raise RuntimeError("commit failed")


def test_rn06_contract_is_not_stored_when_the_commit_fails() -> None:
    # Arrange
    uow = _FailingCommitUnitOfWork()
    # Act
    with pytest.raises(RuntimeError, match="commit failed"):
        RegisterContract(uow).execute(make_contract())
    # Assert
    assert _stored(uow) == ()
