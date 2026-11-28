"""Test data builders with valid defaults (see skill `padrao-testes`)."""

from decimal import Decimal

from conciliacao.domain.money import Money


def brl(amount: str) -> Money:
    """Build a BRL `Money` from a string literal, e.g. ``brl("10.25")``."""
    return Money(Decimal(amount), "BRL")
