"""Private field validators shared by domain entities (RN-40, RN-41)."""

from datetime import date

from conciliacao.domain.errors import DomainError


def require_non_blank_str(name: str, value: object, error: type[DomainError]) -> None:
    """Raise `error` unless `value` is a `str` with at least one non-whitespace char (RN-41)."""
    # Whitespace-only counts as empty: import normalization strips field edges (RN-20).
    if not isinstance(value, str) or not value.strip():
        raise error(f"{name} must be a non-empty str, got {value!r}")


def require_plain_date(name: str, value: object, error: type[DomainError]) -> None:
    """Raise `error` unless `value` is a plain `date` (RN-40)."""
    # `type(...) is date` because `datetime` is a subclass of `date`.
    if type(value) is not date:
        raise error(f"{name} must be a date, got {type(value).__name__}")
