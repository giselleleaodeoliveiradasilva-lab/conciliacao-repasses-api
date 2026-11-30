"""Test data builders with valid defaults (see skill `padrao-testes`)."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from conciliacao.domain.audit import (
    GENESIS_HASH,
    SYSTEM_AUTHOR,
    AuditEntityType,
    AuditEvent,
    AuditEventType,
)
from conciliacao.domain.batch import BatchType, ParsedBatch, batch_content_hash
from conciliacao.domain.contract import Contract
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.money import Money
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus
from conciliacao.domain.stored_result import StoredReconciliationResult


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


_RESULT_ID = UUID(int=10)
_KEY = MatchKey("ACQUIRER_A", "TX-1")
_EVENT_ID = UUID(int=1)
_CORRELATION_ID = UUID(int=99)


def make_stored_result(
    *,
    result_id: UUID = _RESULT_ID,
    key: MatchKey = _KEY,
    status: ReconciliationStatus = ReconciliationStatus.DIVERGENTE,
    discrepancies: tuple[DiscrepancyType, ...] = (DiscrepancyType.VALOR,),
    reference_date: date = date(2026, 3, 20),
    previous_result_id: UUID | None = None,
) -> StoredReconciliationResult:
    """Build a valid `StoredReconciliationResult` (first result of its key by default)."""
    return StoredReconciliationResult(
        result_id=result_id,
        key=key,
        status=status,
        discrepancies=discrepancies,
        reference_date=reference_date,
        previous_result_id=previous_result_id,
    )


def make_audit_event(
    *,
    event_id: UUID = _EVENT_ID,
    event_type: AuditEventType = AuditEventType.TRANSICAO_AUTOMATICA,
    entity_type: AuditEntityType = AuditEntityType.RESULTADO_CONCILIACAO,
    entity_id: UUID = _RESULT_ID,
    previous_state: ReconciliationStatus | None = ReconciliationStatus.PENDENTE,
    new_state: ReconciliationStatus = ReconciliationStatus.CONCILIADO,
    reason: str | None = None,
    author: str = SYSTEM_AUTHOR,
    occurred_at: datetime = datetime(2026, 11, 30, 12, 34, 56, 123456, tzinfo=UTC),
    correlation_id: UUID = _CORRELATION_ID,
    previous_hash: str = GENESIS_HASH,
    hash: str = "ab" * 32,
) -> AuditEvent:
    """Build a valid `AuditEvent` (automatic transition by the engine by default).

    The hash is a placeholder: the domain checks only its format (RN-33 hashes are computed
    by the application).
    """
    return AuditEvent(
        event_id=event_id,
        event_type=event_type,
        entity_type=entity_type,
        entity_id=entity_id,
        previous_state=previous_state,
        new_state=new_state,
        reason=reason,
        author=author,
        occurred_at=occurred_at,
        correlation_id=correlation_id,
        previous_hash=previous_hash,
        hash=hash,
    )
