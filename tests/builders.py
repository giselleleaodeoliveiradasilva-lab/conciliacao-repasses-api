"""Test data builders with valid defaults (see skill `padrao-testes`)."""

from datetime import date
from decimal import Decimal

from conciliacao.domain.contract import Contract
from conciliacao.domain.money import Money


def brl(amount: str) -> Money:
    """Build a BRL `Money` from a string literal, e.g. ``brl("10.25")``."""
    return Money(Decimal(amount), "BRL")


def make_contract(
    *,
    source: str = "ACQUIRER_A",
    currency: str = "BRL",
    fee_rate: Decimal = Decimal("0.0199"),
    fixed_fee: Money | None = None,
    amount_tolerance: Money | None = None,
    valid_from: date = date(2026, 1, 1),
    valid_until: date | None = None,
) -> Contract:
    """Build a valid `Contract`; tests override only what matters to them."""
    resolved_fixed_fee = fixed_fee if fixed_fee is not None else Money(Decimal("0.50"), currency)
    if amount_tolerance is None:
        # Omitted on purpose so the contract applies its own default (RN-05).
        return Contract(
            source=source,
            currency=currency,
            fee_rate=fee_rate,
            fixed_fee=resolved_fixed_fee,
            valid_from=valid_from,
            valid_until=valid_until,
        )
    return Contract(
        source=source,
        currency=currency,
        fee_rate=fee_rate,
        fixed_fee=resolved_fixed_fee,
        valid_from=valid_from,
        valid_until=valid_until,
        amount_tolerance=amount_tolerance,
    )
