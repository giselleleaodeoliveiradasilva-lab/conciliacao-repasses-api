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
