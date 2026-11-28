"""Test data builders with valid defaults (see skill `padrao-testes`)."""

from datetime import date
from decimal import Decimal

from conciliacao.domain.batch import BatchType, ParsedBatch, batch_content_hash
from conciliacao.domain.contract import Contract
from conciliacao.domain.entities import LedgerEntry, Settlement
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
    settlement_days: int = 2,
    date_tolerance_days: int = 1,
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
            settlement_days=settlement_days,
            date_tolerance_days=date_tolerance_days,
            valid_from=valid_from,
            valid_until=valid_until,
        )
    return Contract(
        source=source,
        currency=currency,
        fee_rate=fee_rate,
        fixed_fee=resolved_fixed_fee,
        settlement_days=settlement_days,
        date_tolerance_days=date_tolerance_days,
        valid_from=valid_from,
        valid_until=valid_until,
        amount_tolerance=amount_tolerance,
    )


def make_ledger_entry(
    *,
    source: str = "ACQUIRER_A",
    transaction_id: str = "TX-1",
    transaction_date: date = date(2026, 3, 10),
    gross_amount: Money | None = None,
) -> LedgerEntry:
    """Build a valid `LedgerEntry`; tests override only what matters to them."""
    return LedgerEntry(
        source=source,
        transaction_id=transaction_id,
        transaction_date=transaction_date,
        gross_amount=gross_amount if gross_amount is not None else brl("100.00"),
    )


def make_settlement(
    *,
    source: str = "ACQUIRER_A",
    transaction_id: str = "TX-1",
    settlement_id: str = "ST-1",
    settlement_date: date = date(2026, 3, 12),
    net_amount: Money | None = None,
    gross_amount: Money | None = None,
) -> Settlement:
    """Build a valid `Settlement` (no informative gross amount unless given)."""
    return Settlement(
        source=source,
        transaction_id=transaction_id,
        settlement_id=settlement_id,
        settlement_date=settlement_date,
        net_amount=net_amount if net_amount is not None else brl("97.51"),
        gross_amount=gross_amount,
    )


def make_parsed_batch(
    first: LedgerEntry | Settlement,
    *rest: LedgerEntry | Settlement,
    content_hash: str | None = None,
) -> ParsedBatch:
    """Build a `ParsedBatch` of the type and source of `first`.

    Unless given, the hash is computed from a header line and one line per record key, in
    the given order, so batches with other records (or another order) get another hash.
    """
    records = (first, *rest)
    batch_type = (
        BatchType.LEDGER_ENTRIES if isinstance(first, LedgerEntry) else BatchType.SETTLEMENTS
    )
    if content_hash is None:
        keys = [
            [record.transaction_id if isinstance(record, LedgerEntry) else record.settlement_id]
            for record in records
        ]
        content_hash = batch_content_hash(first.source, [["key"], *keys])
    return ParsedBatch(
        source=first.source, batch_type=batch_type, content_hash=content_hash, records=records
    )
