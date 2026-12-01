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


def require_storable_text(name: str, value: str, error: type[DomainError]) -> None:
    """Raise `error` if `value` holds NUL or is not encodable in UTF-8 (RN-33, RN-41).

    NUL cannot be stored in a PostgreSQL text column and a lone surrogate has no UTF-8 form:
    either would break the round trip of the text to the database and back.
    """
    if "\x00" in value:
        raise error(f"{name} must not contain NUL (U+0000)")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as cause:
        raise error(f"{name} must be encodable in UTF-8") from cause
