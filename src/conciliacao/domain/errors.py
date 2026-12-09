"""Domain exceptions (RN-42).

Every exception raised by the domain derives from `DomainError` and has a specific name.
"""

from collections.abc import Iterable
from dataclasses import dataclass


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


class IdempotencyKeyReusedError(DomainError):
    """An ``Idempotency-Key`` already used on the route with a different request (RN-22).

    The message is fixed and never quotes the key. Mapped to HTTP 409 at the API boundary;
    that 409 is not stored for the key.
    """

    def __init__(self) -> None:
        super().__init__("the idempotency key was already used with a different request")


class InvalidReconciliationResultError(DomainError):
    """A stored reconciliation result has an invalid field (RN-12, RN-30, RN-40).

    E.g. discrepancies out of the fixed `DiscrepancyType` order or repeated, a blank key part,
    an identifier that is not a `UUID` or a result pointing to itself as its previous one.
    """


class StaleReconciliationResultError(DomainError):
    """A new result does not point to the current result of its key (RN-30).

    The history of a key is linear: the first result has no previous one and every new
    result points to the current (most recent) one, which is never changed. Raised when the
    previous result given is missing, older than the current one, of another key, or absent
    while the key already has a result. Nothing is stored.
    """


class InvalidTransitionError(DomainError):
    """A status transition not allowed by RN-30 for its kind.

    Allowed: automatic ``PENDENTE`` to ``CONCILIADO``/``DIVERGENTE``/``DUPLICADO``; adjustment
    ``DIVERGENTE`` to ``CONCILIADO``; resolution ``DUPLICADO`` to ``CONCILIADO``/``DIVERGENTE``;
    reversal ``CONCILIADO`` to ``PENDENTE``. Anything else raises this error and nothing is
    stored. HTTP 409 at the API (ADR-0018).
    """


class ReconciliationResultNotFoundError(DomainError):
    """No stored reconciliation result has the given ``result_id`` (RN-30, ADR-0017).

    Raised by the manual actions (adjustment, resolution, reversal), which store nothing, and
    by `GetReconciliationResult`. HTTP 404 at the API (ADR-0018).
    """


class InvalidManualActionError(DomainError):
    """A manual action (adjustment, resolution, reversal) has invalid input (RN-30, RN-31).

    E.g. a blank reason or author, an author or reason over its length limit, the reserved
    engine author ``sistema`` (ignoring case and edge spaces), text with NUL or not encodable
    in UTF-8, or discrepancies that do not fit the new status (RN-11 to RN-14). Nothing is
    stored.
    """


class InvalidReferenceDateError(DomainError):
    """The reference date of a reconciliation run is not a plain `date` (RN-13, RN-40).

    A `datetime` (a subclass of `date`) is rejected too: the reference date is a business
    date, never an instant, and never taken from the system clock (RN-16).
    """


class InvalidAuditEventError(DomainError):
    """An audit event has an invalid field (RN-31, RN-33, RN-40).

    E.g. a manual event (adjustment, resolution, reversal) without a reason, a blank author,
    a naive instant, or a hash that is not 64 lowercase hexadecimal characters.
    """


class InvalidBatchError(DomainError):
    """A batch is invalid (RN-20).

    E.g. records of another type or of another source than the batch, a batch without
    records (header only), a content hash that is not a lowercase SHA-256 hex digest, or
    content that is not text split into fields.
    """


@dataclass(frozen=True, slots=True)
class BatchValidationIssue:
    """One problem found while reading a batch file (RN-41).

    Attributes:
        line: Physical line of the file where the record starts (header line = 1), or
            ``None`` for problems of the whole file (size, encoding, empty file, source).
        field: Name of the column, or ``None`` for problems of the file, of the header or
            of a whole line.
        message: Reason of the problem. Never echoes the content of the file, which may hold
            sensitive data.
    """

    line: int | None
    field: str | None
    message: str

    def __str__(self) -> str:
        location = [] if self.line is None else [f"line {self.line}"]
        if self.field is not None:
            location.append(f"field {self.field}")
        return ": ".join([", ".join(location), self.message] if location else [self.message])


_MAX_ISSUES_IN_MESSAGE = 20


class BatchValidationError(DomainError):
    """Every problem found in a batch file, reported together; nothing is stored (RN-41).

    Attributes:
        issues: The problems, in file order, as an immutable tuple (never empty). The
            exception message lists at most the first 20; `issues` keeps all of them.

    Raises:
        ValueError: If built without any issue.
    """

    __slots__ = ("_issues",)

    def __init__(self, issues: Iterable[BatchValidationIssue]) -> None:
        collected = tuple(issues)
        if not collected:
            raise ValueError("BatchValidationError needs at least one issue")
        listed = "; ".join(str(issue) for issue in collected[:_MAX_ISSUES_IN_MESSAGE])
        hidden = len(collected) - _MAX_ISSUES_IN_MESSAGE
        more = f"; ... and {hidden} more" if hidden > 0 else ""
        super().__init__(f"batch has {len(collected)} validation issue(s): {listed}{more}")
        self._issues = collected

    def __reduce__(
        self,
    ) -> tuple[type["BatchValidationError"], tuple[tuple[BatchValidationIssue, ...]]]:
        # `BaseException` would rebuild from `args` (the message), losing `issues` on
        # pickle/copy; rebuild from the issues instead, which also recreates the message.
        return (type(self), (self._issues,))

    @property
    def issues(self) -> tuple[BatchValidationIssue, ...]:
        """The problems found, in file order."""
        return self._issues
