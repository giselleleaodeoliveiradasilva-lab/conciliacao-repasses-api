"""`Money` value object and the single monetary rounding point (RN-01, RN-02, RN-03)."""

import re
from dataclasses import dataclass
from decimal import (
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    Inexact,
    InvalidOperation,
    Overflow,
)
from typing import cast

from conciliacao.domain.errors import (
    CurrencyMismatchError,
    InvalidAmountError,
    InvalidCurrencyError,
)

CENT = Decimal("0.01")
"""Monetary precision: 2 decimal places (RN-03)."""

_MONEY_EXPONENT = -2

# ISO 4217 alphabetic code: exactly three uppercase ASCII letters (format check only).
_ISO_4217_PATTERN = re.compile(r"[A-Z]{3}")

# Private context so results never depend on the (mutable, thread-local) global context
# and its default 28-digit precision. With maximum precision, additions and subtractions of
# finite values are exact; `Inexact` is trapped anyway so that no implicit rounding can ever
# happen silently (RN-03). Explicit rounding only happens in `round_half_even`.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    rounding=ROUND_HALF_EVEN,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, DivisionByZero, Overflow, Inexact],
)
_ROUNDING_CONTEXT = Context(
    prec=MAX_PREC,
    rounding=ROUND_HALF_EVEN,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, DivisionByZero, Overflow],
)


def _require_finite_decimal(value: object) -> Decimal:
    """Return `value` if it is a finite `Decimal`, otherwise raise `InvalidAmountError`."""
    # `float` (and any other type) is rejected outright: RN-01 forbids floats and
    # requires monetary values to already be `Decimal` built from `str`/`int`.
    if not isinstance(value, Decimal):
        raise InvalidAmountError(f"amount must be a Decimal, got {type(value).__name__}")
    # `is_finite` is safe for sNaN (comparisons would raise InvalidOperation).
    if not value.is_finite():
        raise InvalidAmountError(f"amount must be finite, got {value!r}")
    return value


def _quantize_to_cents(value: Decimal, context: Context) -> Decimal:
    """Quantize a finite `Decimal` to exactly 2 decimal places using `context`.

    Arithmetic (no digit tuples), so huge exponents are not expanded in Python memory.
    Values whose 2-place representation cannot be built (coefficient beyond the maximum
    context precision, or not allocatable) raise `InvalidAmountError` instead of leaking
    `decimal`/memory errors (RN-42). Negative zero is normalized to zero so the
    representation is deterministic.
    """
    try:
        result = value.quantize(CENT, rounding=ROUND_HALF_EVEN, context=context)
    except (InvalidOperation, Overflow, MemoryError) as error:
        raise InvalidAmountError(
            f"amount cannot be represented with 2 decimal places: {value}"
        ) from error
    return result.copy_abs() if result.is_zero() else result


def round_half_even(value: Decimal) -> Decimal:
    """Round an intermediate value to 2 decimal places with ROUND_HALF_EVEN.

    Implements RN-03. This is the single monetary rounding point of the domain; it must be
    called only where RN-04 defines a rounding step. The input keeps full precision
    (intermediate values are never rounded implicitly). The result does not depend on the
    global `decimal` context.

    Examples: 0.125 -> 0.12; 0.135 -> 0.14; 0.1251 -> 0.13.

    Raises:
        InvalidAmountError: If `value` is not a finite `Decimal` or cannot be represented
            with 2 decimal places.
    """
    return _quantize_to_cents(_require_finite_decimal(value), _ROUNDING_CONTEXT)


@dataclass(frozen=True, slots=True)
class Money:
    """Immutable monetary amount in a given currency (RN-01, RN-02).

    The amount must be a finite `Decimal` with at most 2 decimal places; it is never
    rounded on construction (RN-01). It is stored normalized to exactly 2 decimal places.
    Equality and hash are value based (``Money(Decimal("10.5"), "BRL") ==
    Money(Decimal("10.50"), "BRL")``); different currencies are never equal.

    Raises:
        InvalidAmountError: If `amount` is not a finite `Decimal`, has more than
            2 decimal places or cannot be represented with 2 decimal places.
        InvalidCurrencyError: If `currency` is not a three-letter uppercase ISO 4217 code.
    """

    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        amount = _require_finite_decimal(self.amount)
        exponent = cast(int, amount.as_tuple().exponent)  # int for finite values
        if exponent < _MONEY_EXPONENT:
            # Rejected by exponent, not by value: "10.250" is rejected too (RN-01, no
            # silent normalization of input with more than 2 places).
            raise InvalidAmountError(
                f"amount must not have more than 2 decimal places, got {amount}"
            )
        if not isinstance(self.currency, str) or not _ISO_4217_PATTERN.fullmatch(self.currency):
            raise InvalidCurrencyError(
                f"currency must be an ISO 4217 code (3 uppercase letters), got {self.currency!r}"
            )
        # Exact: the exponent check above guarantees no digit is discarded (Inexact trapped).
        object.__setattr__(self, "amount", _quantize_to_cents(amount, _EXACT_CONTEXT))

    def _check_same_currency(self, other: "Money") -> None:
        if self.currency != other.currency:
            raise CurrencyMismatchError(
                f"cannot operate on different currencies: {self.currency} and {other.currency}"
            )

    def __add__(self, other: object) -> "Money":
        if not isinstance(other, Money):
            return NotImplemented
        self._check_same_currency(other)
        return Money(_EXACT_CONTEXT.add(self.amount, other.amount), self.currency)

    def __sub__(self, other: object) -> "Money":
        if not isinstance(other, Money):
            return NotImplemented
        self._check_same_currency(other)
        return Money(_EXACT_CONTEXT.subtract(self.amount, other.amount), self.currency)

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        self._check_same_currency(other)
        return self.amount < other.amount

    def __le__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        self._check_same_currency(other)
        return self.amount <= other.amount

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        self._check_same_currency(other)
        return self.amount > other.amount

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        self._check_same_currency(other)
        return self.amount >= other.amount
