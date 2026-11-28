"""Domain exceptions (RN-42).

Every exception raised by the domain derives from `DomainError` and has a specific name.
"""


class DomainError(Exception):
    """Base class for all domain errors (RN-42)."""


class InvalidAmountError(DomainError):
    """Monetary amount is not a finite `Decimal` with at most 2 decimal places (RN-01)."""


class InvalidCurrencyError(DomainError):
    """Currency code does not follow the ISO 4217 format (RN-02)."""


class CurrencyMismatchError(DomainError):
    """Operation attempted between `Money` values of different currencies (RN-02)."""


class InvalidContractError(DomainError):
    """Contract terms are invalid, e.g. negative fixed fee or tolerance (RN-04, RN-05)."""


class InvalidFeeRateError(InvalidContractError):
    """Fee rate is not a finite `Decimal` with up to 6 places and ``0 <= rate < 1`` (RN-04)."""


class NonPositiveNetAmountError(DomainError):
    """Expected net amount computed by RN-04 is zero or negative."""


class ContractNotFoundError(DomainError):
    """No contract of the source is active on the transaction date (RN-06)."""


class AmbiguousContractError(DomainError):
    """More than one contract of the source is active on the transaction date (RN-06)."""


class InvalidLedgerEntryError(DomainError):
    """Ledger entry fields are invalid, e.g. empty `transaction_id` (RN-40, RN-41)."""


class InvalidSettlementError(DomainError):
    """Settlement fields are invalid, e.g. empty `settlement_id` (RN-40, RN-41)."""


class DuplicateLedgerEntryError(DomainError):
    """More than one ledger entry shares the match key ``(source, transaction_id)`` (RN-10).

    A ledger entry is unique by that key (RN-21), so the match cannot be built.
    """


class DuplicateSettlementError(DomainError):
    """A `settlement_id` repeats within the same match key ``(source, transaction_id)``.

    Defensive check of `match_by_key` (RN-21): repeated rows of the same settlement are not
    a duplicate charge (RN-14), so the match cannot be built. Global uniqueness by
    ``(source, settlement_id)`` is not checked by the engine: per RN-21 it is the
    responsibility of the application, of batch idempotency (RN-20) and of the database
    constraint.
    """


class DateOutOfRangeError(DomainError):
    """A date computation falls outside the range supported by `date` (RN-17, RN-42).

    E.g. adding a huge settlement term; the underlying `OverflowError` is chained.
    """


class ConflictingRecordError(DomainError):
    """A record already exists with the same business key and different content (RN-21).

    Keys: ``(source, transaction_id)`` for ledger entries and ``(source, settlement_id)``
    for settlements. The stored record is never overwritten; raised inside a unit of work,
    it makes the whole batch be rolled back. Mapped to HTTP 409 at the API boundary.
    """


class InvalidBatchError(DomainError):
    """A batch is invalid (RN-20).

    E.g. records of another type or of another source than the batch, a batch without
    records (header only), a content hash that is not a lowercase SHA-256 hex digest, or
    content that is not text split into fields.
    """
