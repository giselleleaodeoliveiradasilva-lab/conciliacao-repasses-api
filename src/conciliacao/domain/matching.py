"""Exact matching of ledger entries and settlements by ``(source, transaction_id)`` (RN-10).

Only groups records and describes the shape of each group. No status or discrepancy is
assigned here: classification (RN-11 to RN-15) is a separate step.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum

from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import DuplicateLedgerEntryError, DuplicateSettlementError


@dataclass(frozen=True, slots=True, order=True)
class MatchKey:
    """Match key ``(source, transaction_id)`` (RN-10).

    Ordered field by field with plain `str` comparison (``"TX-10" < "TX-2"``), which gives
    the stable result order required by RN-16.
    """

    source: str
    transaction_id: str


class MatchShape(Enum):
    """Shape of a match group; not a reconciliation status (RN-10, RN-14)."""

    PAIR = "PAIR"
    """One ledger entry and one settlement (1:1)."""
    LEDGER_ONLY = "LEDGER_ONLY"
    """Ledger entry without settlement."""
    SETTLEMENT_ONLY = "SETTLEMENT_ONLY"
    """Settlement without ledger entry."""
    MULTIPLE_SETTLEMENTS = "MULTIPLE_SETTLEMENTS"
    """More than one settlement with different `settlement_id`, with or without entry."""


@dataclass(frozen=True, slots=True)
class MatchGroup:
    """All records sharing one match key, as built by `match_by_key` (RN-10).

    Attributes:
        key: The shared ``(source, transaction_id)``.
        ledger_entry: The ledger entry with this key, or ``None``.
        settlements: Settlements with this key, ordered by `settlement_id` (RN-16).
    """

    key: MatchKey
    ledger_entry: LedgerEntry | None
    settlements: tuple[Settlement, ...]

    @property
    def shape(self) -> MatchShape:
        """Shape of the group, derived from how many records each side has."""
        if len(self.settlements) > 1:
            return MatchShape.MULTIPLE_SETTLEMENTS
        if not self.settlements:
            return MatchShape.LEDGER_ONLY
        return MatchShape.PAIR if self.ledger_entry is not None else MatchShape.SETTLEMENT_ONLY


def match_by_key(
    ledger_entries: Iterable[LedgerEntry], settlements: Iterable[Settlement]
) -> tuple[MatchGroup, ...]:
    """Group ledger entries and settlements by exact ``(source, transaction_id)`` (RN-10).

    There is no fuzzy matching: keys are compared as given (case and spaces included).

    Order (RN-16): groups are sorted by ``(source, transaction_id)`` and settlements inside
    a group by `settlement_id`, both with plain `str` comparison by code point (no natural
    or locale-aware ordering: ``"TX-10" < "TX-2"``). The result does not depend on the
    input order.

    Uniqueness (RN-21): the checks below are defensive and limited to each match key.
    Global uniqueness of settlements by ``(source, settlement_id)`` is not checked here;
    it is the responsibility of the application, of batch idempotency (RN-20) and of the
    database constraint.

    Raises:
        DuplicateLedgerEntryError: If two ledger entries share a key (RN-10, RN-21).
        DuplicateSettlementError: If a `settlement_id` repeats within the same match key
            ``(source, transaction_id)`` (RN-21); distinct `settlement_id` values form a
            `MULTIPLE_SETTLEMENTS` group.
    """
    entries_by_key: dict[MatchKey, LedgerEntry] = {}
    for entry in ledger_entries:
        key = MatchKey(entry.source, entry.transaction_id)
        if key in entries_by_key:
            raise DuplicateLedgerEntryError(
                f"more than one ledger entry for source {key.source!r} "
                f"and transaction_id {key.transaction_id!r}"
            )
        entries_by_key[key] = entry

    settlements_by_key: defaultdict[MatchKey, dict[str, Settlement]] = defaultdict(dict)
    for settlement in settlements:
        key = MatchKey(settlement.source, settlement.transaction_id)
        same_key = settlements_by_key[key]
        if settlement.settlement_id in same_key:
            raise DuplicateSettlementError(
                f"more than one settlement for source {key.source!r}, transaction_id "
                f"{key.transaction_id!r} and settlement_id {settlement.settlement_id!r}"
            )
        same_key[settlement.settlement_id] = settlement

    return tuple(
        MatchGroup(
            key=key,
            ledger_entry=entries_by_key.get(key),
            settlements=tuple(
                settlements_by_key[key][settlement_id]
                for settlement_id in sorted(settlements_by_key.get(key, {}))
            ),
        )
        for key in sorted(entries_by_key.keys() | settlements_by_key.keys())
    )
