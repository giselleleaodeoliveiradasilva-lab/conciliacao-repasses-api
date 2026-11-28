"""Private `decimal` context shared by the domain for exact arithmetic (RN-01, RN-03)."""

from decimal import (
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
    ROUND_HALF_EVEN,
    Context,
    DivisionByZero,
    Inexact,
    InvalidOperation,
    Overflow,
)

EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    rounding=ROUND_HALF_EVEN,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, DivisionByZero, Overflow, Inexact],
)
"""Context for exact arithmetic, independent of the global `decimal` context.

Results never depend on the (mutable, thread-local) global context and its default 28-digit
precision. With maximum precision, additions, subtractions and multiplications of finite
values are exact; `Inexact` is trapped anyway so that no implicit rounding can ever happen
silently (RN-03). Explicit rounding only happens in `money.round_half_even`.
"""
