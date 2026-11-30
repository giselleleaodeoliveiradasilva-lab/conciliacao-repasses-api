"""Use cases `RegisterContract` and `ListContracts` (RN-04 to RN-06, RN-16)."""

from conciliacao.application.ports import UnitOfWork
from conciliacao.domain.contract import Contract


class RegisterContract:
    """Store a contract in its own unit of work.

    The `Contract` arrives already built, so its terms were validated by the domain
    (RN-04, RN-05, RN-17, RN-40). There is no identity rule for contracts: duplicated or
    overlapping contracts are stored as given; picking the single active one is RN-06, at
    reconciliation time (`AmbiguousContractError`).
    """

    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    def execute(self, contract: Contract) -> Contract:
        """Store `contract`, commit and return it."""
        with self._uow as uow:
            self.apply(uow, contract)
            uow.commit()
        return contract

    @staticmethod
    def apply(uow: UnitOfWork, contract: Contract) -> Contract:
        """Store `contract` inside the already open `uow`, without committing (RN-22)."""
        uow.contracts.add(contract)
        return contract


class ListContracts:
    """Read every stored contract, without filters (RN-16)."""

    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    def execute(self) -> tuple[Contract, ...]:
        """Return every contract in insertion order (deterministic, RN-16)."""
        with self._uow as uow:
            return uow.contracts.list_all()
