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
