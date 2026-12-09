"""Strict text formats of external input, shared by every boundary (RN-01, RN-04, RN-05,
RN-20, RN-40, RN-41).

The CSV reader (`conciliacao.infrastructure.csv`) and the API (`conciliacao.api`) read the
same texts: amounts, fee rates, ISO dates and the batch/contract source. They are in the
domain, the one layer both may import (the API must not import the infrastructure, ADR-0001),
next to `MAX_IDENTIFIER_LENGTH`, so the rules exist once. Pure standard library.

Every rejection carries a fixed reason that never echoes the value, which may be sensitive.
"""

import re
from datetime import date
from decimal import Decimal

from conciliacao.domain.entities import MAX_IDENTIFIER_LENGTH
from conciliacao.domain.errors import DomainError

# ASCII classes on purpose: `\d` would also accept other Unicode digits, which `Decimal`
# and `date.fromisoformat` would then read (e.g. Arabic-Indic digits). Always `fullmatch`.
_AMOUNT = re.compile(r"[0-9]+(?:\.[0-9]{1,2})?")
_AMOUNT_TOO_MANY_PLACES = re.compile(r"[0-9]+\.[0-9]{3,}")
_FEE_RATE = re.compile(r"[0-9]+(?:\.[0-9]{1,6})?")
_FEE_RATE_TOO_MANY_PLACES = re.compile(r"[0-9]+\.[0-9]{7,}")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
# NUMERIC(18,2) holds up to 16 integer digits (RN-41): larger amounts are rejected here
# instead of failing later in the database with a raw "numeric field overflow".
_AMOUNT_LIMIT = Decimal("1E16")
_ONE = Decimal("1")
_SURROGATES = range(0xD800, 0xE000)  # U+D800 to U+DFFF
MIN_BUSINESS_DATE = date(1900, 1, 1)
"""First business date accepted at the boundary (RN-41, ADR-0019)."""
MAX_BUSINESS_DATE = date(2999, 12, 31)
"""Last business date accepted at the boundary (RN-41, ADR-0019)."""
_DATE_RANGE = (
    f"date must be between {MIN_BUSINESS_DATE.isoformat()} and {MAX_BUSINESS_DATE.isoformat()}"
)
_NUL = "\x00"


class InvalidInputFormatError(DomainError):
    """A text of external input does not follow its strict format (RN-41).

    Attributes:
        reason: Fixed description of the problem; never contains the value.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def parse_amount(text: str, *, allow_zero: bool) -> Decimal:
    """Read a monetary amount: ASCII digits, optional point and 1 or 2 places (RN-01, RN-41).

    Leading zeros are accepted; sign, exponent, thousands separator, decimal comma and
    spaces are rejected. Places are counted as written and never rounded (RN-01). At most
    16 integer digits (``NUMERIC(18,2)``).

    Args:
        text: The amount as received.
        allow_zero: ``True`` for terms that may be zero (fixed fee, amount tolerance,
            RN-04, RN-05); ``False`` for gross and net amounts, which must be ``> 0``.

    Raises:
        InvalidInputFormatError: If the text breaks any of the rules above.
    """
    if _AMOUNT.fullmatch(text) is None:
        if _AMOUNT_TOO_MANY_PLACES.fullmatch(text) is not None:
            raise InvalidInputFormatError("amount must not have more than 2 decimal places")
        raise InvalidInputFormatError(
            "amount must be digits with an optional decimal point and 1 or 2 decimal places"
        )
    amount = Decimal(text)  # built from the text (RN-01)
    if not allow_zero and amount <= 0:
        raise InvalidInputFormatError("amount must be greater than zero")
    if amount >= _AMOUNT_LIMIT:
        raise InvalidInputFormatError("amount exceeds 16 integer digits (NUMERIC(18,2))")
    return amount


def parse_fee_rate(text: str) -> Decimal:
    """Read a fee rate: ASCII digits, optional point and 1 to 6 places, ``< 1`` (RN-04, RN-41).

    Sign, exponent, thousands separator, decimal comma and spaces are rejected; places are
    counted as written, so ``0.0199000`` is rejected, never rounded.

    Raises:
        InvalidInputFormatError: If the text breaks any of the rules above.
    """
    if _FEE_RATE.fullmatch(text) is None:
        if _FEE_RATE_TOO_MANY_PLACES.fullmatch(text) is not None:
            raise InvalidInputFormatError("fee_rate must not have more than 6 decimal places")
        raise InvalidInputFormatError(
            "fee_rate must be digits with an optional decimal point and 1 to 6 decimal places"
        )
    rate = Decimal(text)  # built from the text (RN-01)
    if rate >= _ONE:
        raise InvalidInputFormatError("fee_rate must be less than 1")
    return rate


def parse_iso_date(text: str) -> date:
    """Read a business date written exactly as ``YYYY-MM-DD`` (RN-40, RN-41).

    `date.fromisoformat` alone also accepts ``20260310`` and ``2026-W11-2``; the pattern is
    checked first. The date must exist and lie in the business range
    [`MIN_BUSINESS_DATE`, `MAX_BUSINESS_DATE`] (RN-41): every business date of external
    input (CSV and API) is read here, so the range applies to all of them (ADR-0019).

    Raises:
        InvalidInputFormatError: If the text is not ``YYYY-MM-DD``, the date does not exist
            or it is outside the business range.
    """
    if _DATE.fullmatch(text) is None:
        raise InvalidInputFormatError("date must be in the format YYYY-MM-DD")
    try:
        day = date.fromisoformat(text)
    except ValueError:
        raise InvalidInputFormatError("date does not exist") from None
    if not MIN_BUSINESS_DATE <= day <= MAX_BUSINESS_DATE:
        raise InvalidInputFormatError(_DATE_RANGE)
    return day


def source_problems(source: str) -> tuple[str, ...]:
    """Every problem of a source, in a fixed order; empty when it is valid (RN-20, RN-41).

    - blank (``str.strip()``, so Unicode spaces such as NBSP count) → only that problem;
    - space or TAB at the edges: rejected, not fixed, because the source enters the batch
      hash as given (RN-20);
    - a NUL character (U+0000);
    - a surrogate code point (U+D800 to U+DFFF): the JSON escape of one decodes to it, and no
      UTF-8 encoder (the database, the JSON response) accepts it; a strict UTF-8 reader (the
      CSV) never produces one;
    - more than `MAX_IDENTIFIER_LENGTH` characters (code points), counted as given.
    """
    if not source.strip():
        return ("source must not be empty",)
    problems: list[str] = []
    if source != source.strip(" \t"):
        problems.append("source must not have spaces or tabs at the edges")
    if _NUL in source:
        problems.append("source must not contain a NUL character")
    if any(ord(char) in _SURROGATES for char in source):
        problems.append("source must not contain a surrogate code point")
    if len(source) > MAX_IDENTIFIER_LENGTH:
        problems.append(f"source must not exceed {MAX_IDENTIFIER_LENGTH} characters")
    return tuple(problems)
