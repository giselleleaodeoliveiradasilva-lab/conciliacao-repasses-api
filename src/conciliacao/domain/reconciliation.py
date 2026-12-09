"""Reconciliation engine: status classification of match groups (RN-11 to RN-16).

Pure function of its inputs: no system clock (the reference date is a parameter, RN-16) and
every date computation goes through the `SettlementCalendar` port (RN-17, ADR-0007).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from enum import Enum

from conciliacao.domain.contract import (
    Contract,
    expected_net_amount,
    net_amounts_match,
    select_active_contract,
)
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import (
    AmbiguousContractError,
    ContractNotFoundError,
    DateOutOfRangeError,
    NonPositiveNetAmountError,
)
from conciliacao.domain.matching import MatchGroup, MatchKey, MatchShape, match_by_key
from conciliacao.domain.settlement_calendar import SettlementCalendar, expected_date


class ReconciliationStatus(Enum):
    """Status of a match key; values stay in Portuguese (RN-11 to RN-15).

    Precedence (RN-15): ``DUPLICADO > DIVERGENTE > PENDENTE > CONCILIADO``.
    """

    CONCILIADO = "CONCILIADO"
    DIVERGENTE = "DIVERGENTE"
    PENDENTE = "PENDENTE"
    DUPLICADO = "DUPLICADO"


class DiscrepancyType(Enum):
    """Kind of discrepancy found for a match key; values stay in Portuguese (RN-12, RN-14).

    The declaration order is the fixed order in which discrepancies are reported.
    """

    VALOR = "VALOR"
    PRAZO = "PRAZO"
    MOEDA = "MOEDA"
    ORFAO_INTERNO = "ORFAO_INTERNO"
    ORFAO_EXTERNO = "ORFAO_EXTERNO"
    DUPLICIDADE = "DUPLICIDADE"


_DISCREPANCY_ORDER = {kind: index for index, kind in enumerate(DiscrepancyType)}


@dataclass(frozen=True, slots=True)
class ReconciliationResult:
    """Immutable classification of one match key (RN-11 to RN-16, RN-30).

    Attributes:
        key: The classified ``(source, transaction_id)``.
        status: Resulting status after the RN-15 precedence.
        discrepancies: Every discrepancy found (RN-12), in `DiscrepancyType` declaration
            order; empty for `CONCILIADO` and `PENDENTE`.
        ledger_entry: The ledger entry of the group, or ``None``.
        settlements: The settlements of the group, ordered by `settlement_id`.
    """

    key: MatchKey
    status: ReconciliationStatus
    discrepancies: tuple[DiscrepancyType, ...]
    ledger_entry: LedgerEntry | None
    settlements: tuple[Settlement, ...]


def reconcile(
    settlements: Iterable[Settlement],
    ledger_entries: Iterable[LedgerEntry],
    contracts: Iterable[Contract],
    calendar: SettlementCalendar,
    reference_date: date,
) -> tuple[ReconciliationResult, ...]:
    """Classify every match key of the inputs into a status (RN-11 to RN-16).

    Records are grouped by `match_by_key` (RN-10) and each group is classified by shape:

    - more than one settlement: `DUPLICADO` with `DUPLICIDADE` only; nothing else is
      evaluated and no contract is looked up (RN-14);
    - pair: discrepancies `MOEDA`/`VALOR`/`PRAZO` against the contract active on the
      transaction date (RN-04 to RN-06, RN-11, RN-12, RN-17);
    - ledger entry only: `PENDENTE` while ``reference_date <= expected_date + tolerance``,
      then `DIVERGENTE` with `ORFAO_INTERNO` (RN-13);
    - settlement only: same with ``settlement_date + tolerance`` and the contract active
      on the settlement date, then `ORFAO_EXTERNO` (RN-13).

    A group whose contract is not found or is ambiguous is `PENDENTE` (RN-06). A group (other
    than `DUPLICADO`) whose date computation leaves the supported date range is `PENDENTE`
    without discrepancies, and the other keys are classified as usual (RN-13, ADR-0019).
    Results are ordered by key and do not depend on input order (RN-16).

    `reference_date` must be a plain `date` (RN-40; `datetime` is not accepted). It is not
    validated here: that check is the responsibility of the caller (application/boundary).

    Raises:
        DuplicateLedgerEntryError: If two ledger entries share a key (from `match_by_key`).
        DuplicateSettlementError: If a `settlement_id` repeats within a key (idem).
    """
    # Materialized once: contracts are looked up for every group.
    all_contracts = tuple(contracts)
    return tuple(
        _classify(group, all_contracts, calendar, reference_date)
        for group in match_by_key(ledger_entries, settlements)
    )


def _classify(
    group: MatchGroup,
    contracts: tuple[Contract, ...],
    calendar: SettlementCalendar,
    reference_date: date,
) -> ReconciliationResult:
    """Classify one group by its shape (see `MatchShape`) and apply RN-15 precedence."""
    entry = group.ledger_entry
    status: ReconciliationStatus
    discrepancies: set[DiscrepancyType]
    if group.shape is MatchShape.MULTIPLE_SETTLEMENTS:
        # RN-14: checked first (top precedence, RN-15); nothing else is evaluated.
        status, discrepancies = ReconciliationStatus.DUPLICADO, {DiscrepancyType.DUPLICIDADE}
    else:
        try:
            status, discrepancies = _classify_single(group, contracts, calendar, reference_date)
        except DateOutOfRangeError:
            # RN-13 (ADR-0019): the expected date cannot be computed; the key alone is
            # PENDENTE without any discrepancy and the run goes on with the other keys.
            status, discrepancies = ReconciliationStatus.PENDENTE, set()
    return ReconciliationResult(
        key=group.key,
        status=status,
        discrepancies=tuple(sorted(discrepancies, key=_DISCREPANCY_ORDER.__getitem__)),
        ledger_entry=entry,
        settlements=group.settlements,
    )


def _classify_single(
    group: MatchGroup,
    contracts: tuple[Contract, ...],
    calendar: SettlementCalendar,
    reference_date: date,
) -> tuple[ReconciliationStatus, set[DiscrepancyType]]:
    """Classify a group with at most one settlement (pair or orphan).

    Raises:
        DateOutOfRangeError: If a date computation leaves the supported date range.
    """
    entry = group.ledger_entry
    if entry is None:  # SETTLEMENT_ONLY
        return _classify_settlement_orphan(
            group.settlements[0], contracts, calendar, reference_date
        )
    if not group.settlements:  # LEDGER_ONLY
        return _classify_ledger_orphan(entry, contracts, calendar, reference_date)
    return _classify_pair(entry, group.settlements[0], contracts, calendar)  # PAIR


def _find_contract(contracts: tuple[Contract, ...], source: str, day: date) -> Contract | None:
    """Return the single contract of `source` active on `day`, or ``None`` (RN-06).

    ``None`` is not an error signal: it means "no usable contract" (none or more than one
    active), which the caller classifies as `PENDENTE` per RN-06.
    """
    try:
        return select_active_contract(contracts, source, day)
    except (ContractNotFoundError, AmbiguousContractError):
        # RN-06: the item is classified PENDENTE until the contract is fixed.
        return None


def _classify_pair(
    entry: LedgerEntry,
    settlement: Settlement,
    contracts: tuple[Contract, ...],
    calendar: SettlementCalendar,
) -> tuple[ReconciliationStatus, set[DiscrepancyType]]:
    """Classify a 1:1 pair (RN-04 to RN-06, RN-11, RN-12, RN-15, RN-17)."""
    contract = _find_contract(contracts, entry.source, entry.transaction_date)
    if contract is None:
        return ReconciliationStatus.PENDENTE, set()

    discrepancies: set[DiscrepancyType] = set()
    non_positive_net = False
    if (
        settlement.net_amount.currency != contract.currency
        or entry.gross_amount.currency != contract.currency
    ):
        # RN-12: currency mismatch; the amount is not compared nor the net computed.
        discrepancies.add(DiscrepancyType.MOEDA)
    else:
        try:
            expected_net = expected_net_amount(entry.gross_amount, contract)
        except NonPositiveNetAmountError:
            non_positive_net = True  # RN-11: never reconciled automatically
        else:
            if not net_amounts_match(settlement.net_amount, expected_net, contract):
                discrepancies.add(DiscrepancyType.VALOR)

    expected = expected_date(entry.transaction_date, contract, calendar)
    # Window [expected - tolerance, expected + tolerance], inclusive (RN-11, RN-17).
    if abs(calendar.days_between(expected, settlement.settlement_date)) > (
        contract.date_tolerance_days
    ):
        discrepancies.add(DiscrepancyType.PRAZO)

    # RN-11 and RN-15 (decided): a non-positive expected net yields PENDENTE only when no
    # discrepancy applies; with a date outside the window the pair is DIVERGENTE with PRAZO.
    if discrepancies:
        return ReconciliationStatus.DIVERGENTE, discrepancies
    if non_positive_net:
        return ReconciliationStatus.PENDENTE, discrepancies
    return ReconciliationStatus.CONCILIADO, discrepancies


def _classify_ledger_orphan(
    entry: LedgerEntry,
    contracts: tuple[Contract, ...],
    calendar: SettlementCalendar,
    reference_date: date,
) -> tuple[ReconciliationStatus, set[DiscrepancyType]]:
    """Classify a ledger entry without settlement (RN-06, RN-13)."""
    contract = _find_contract(contracts, entry.source, entry.transaction_date)
    if contract is None:
        return ReconciliationStatus.PENDENTE, set()
    expected = expected_date(entry.transaction_date, contract, calendar)
    if calendar.days_between(expected, reference_date) <= contract.date_tolerance_days:
        return ReconciliationStatus.PENDENTE, set()
    return ReconciliationStatus.DIVERGENTE, {DiscrepancyType.ORFAO_INTERNO}


def _classify_settlement_orphan(
    settlement: Settlement,
    contracts: tuple[Contract, ...],
    calendar: SettlementCalendar,
    reference_date: date,
) -> tuple[ReconciliationStatus, set[DiscrepancyType]]:
    """Classify a settlement without ledger entry (RN-06, RN-13).

    The tolerance comes from the contract active on the settlement date, since there is no
    transaction date (RN-13).
    """
    contract = _find_contract(contracts, settlement.source, settlement.settlement_date)
    if contract is None:
        return ReconciliationStatus.PENDENTE, set()
    if (
        calendar.days_between(settlement.settlement_date, reference_date)
        <= contract.date_tolerance_days
    ):
        return ReconciliationStatus.PENDENTE, set()
    return ReconciliationStatus.DIVERGENTE, {DiscrepancyType.ORFAO_EXTERNO}
