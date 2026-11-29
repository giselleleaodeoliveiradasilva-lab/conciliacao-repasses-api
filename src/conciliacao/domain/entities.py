"""Ledger entry and settlement entities (RN-05, RN-10, RN-40, RN-41)."""

from dataclasses import dataclass
from datetime import date

from conciliacao.domain._validation import require_non_blank_str, require_plain_date
from conciliacao.domain.errors import (
    CurrencyMismatchError,
    InvalidLedgerEntryError,
    InvalidSettlementError,
)
from conciliacao.domain.money import Money

MAX_IDENTIFIER_LENGTH = 128
"""Maximum length, in characters (code points), of `source`, `transaction_id` and
`settlement_id` (RN-41).

Validated at the boundary (CSV reader, API parameters) and by the database as a defense; not
by the entities, as RN-41 places it. Single source for those layers.
"""


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    """Immutable internal record of what is expected to be received for a transaction.

    Matched to settlements by ``(source, transaction_id)`` (RN-10). Amounts are not checked
    for ``> 0`` here: that is an input validation done at the boundary (RN-41).

    Attributes:
        source: Source (acquirer, gateway or partner) of the transaction.
        transaction_id: Transaction identifier, unique per source (RN-21).
        transaction_date: Business date of the transaction (RN-40).
        gross_amount: Transaction amount before fees (RN-04).

    Raises:
        InvalidLedgerEntryError: If `source` or `transaction_id` is empty, blank or not a
            `str` (RN-41), `transaction_date` is not a plain `date` (RN-40) or
            `gross_amount` is not `Money`.
    """

    source: str
    transaction_id: str
    transaction_date: date
    gross_amount: Money

    def __post_init__(self) -> None:
        require_non_blank_str("source", self.source, InvalidLedgerEntryError)
        require_non_blank_str("transaction_id", self.transaction_id, InvalidLedgerEntryError)
        require_plain_date("transaction_date", self.transaction_date, InvalidLedgerEntryError)
        if not isinstance(self.gross_amount, Money):
            raise InvalidLedgerEntryError(
                f"gross_amount must be Money, got {type(self.gross_amount).__name__}"
            )


@dataclass(frozen=True, slots=True)
class Settlement:
    """Immutable payment actually reported by a source (one row of its statement).

    Matched to ledger entries by ``(source, transaction_id)``; `settlement_id` identifies
    the statement row and tells repeated charges apart (RN-10, RN-14, RN-21). Amounts are
    not checked for ``> 0`` here: that is an input validation done at the boundary (RN-41).

    Attributes:
        source: Source (acquirer, gateway or partner) that paid.
        transaction_id: Identifier of the paid transaction (match key with `source`).
        settlement_id: Identifier of the statement row, unique per source (RN-21).
        settlement_date: Business date of the payment (RN-40).
        net_amount: Amount actually received; the one compared (RN-05).
        gross_amount: Gross amount reported by the source, if any; informative only,
            never compared (RN-05). When present, it must be in the `net_amount` currency;
            the comparison with the contract currency belongs to the reconciliation engine.

    Raises:
        InvalidSettlementError: If `source`, `transaction_id` or `settlement_id` is empty,
            blank or not a `str` (RN-41), `settlement_date` is not a plain `date` (RN-40),
            `net_amount` is not `Money` or `gross_amount` is neither `Money` nor ``None``.
        CurrencyMismatchError: If `gross_amount` is in a currency other than the
            `net_amount` currency (RN-02).
    """

    source: str
    transaction_id: str
    settlement_id: str
    settlement_date: date
    net_amount: Money
    gross_amount: Money | None = None

    def __post_init__(self) -> None:
        require_non_blank_str("source", self.source, InvalidSettlementError)
        require_non_blank_str("transaction_id", self.transaction_id, InvalidSettlementError)
        require_non_blank_str("settlement_id", self.settlement_id, InvalidSettlementError)
        require_plain_date("settlement_date", self.settlement_date, InvalidSettlementError)
        if not isinstance(self.net_amount, Money):
            raise InvalidSettlementError(
                f"net_amount must be Money, got {type(self.net_amount).__name__}"
            )
        if self.gross_amount is not None and not isinstance(self.gross_amount, Money):
            raise InvalidSettlementError(
                f"gross_amount must be Money or None, got {type(self.gross_amount).__name__}"
            )
        if self.gross_amount is not None and self.gross_amount.currency != self.net_amount.currency:
            raise CurrencyMismatchError(
                f"gross_amount currency {self.gross_amount.currency} differs from "
                f"net_amount currency {self.net_amount.currency}"
            )
