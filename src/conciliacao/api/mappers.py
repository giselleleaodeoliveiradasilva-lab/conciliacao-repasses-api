"""Explicit mapping between API schemas and domain/application types (skill §1)."""

from dataclasses import replace
from datetime import UTC, date
from decimal import ROUND_HALF_EVEN, Context, Decimal, Inexact, InvalidOperation

from conciliacao.api.schemas import (
    AuditChainVerificationResponse,
    AuditEventResponse,
    BatchIssueOut,
    BatchTypeName,
    ContractIn,
    ContractResponse,
    ImportBatchResponse,
    ReconciledKeyResponse,
    ReconciliationIn,
    ReconciliationResultResponse,
)
from conciliacao.application.audit import AuditChainVerification
from conciliacao.application.import_batch import ImportBatchResult
from conciliacao.application.reconciliation import ReconciledKey
from conciliacao.domain.audit import AuditEvent
from conciliacao.domain.batch import BatchType
from conciliacao.domain.contract import Contract
from conciliacao.domain.errors import BatchValidationIssue
from conciliacao.domain.input_formats import parse_amount, parse_fee_rate, parse_iso_date
from conciliacao.domain.money import Money
from conciliacao.domain.stored_result import StoredReconciliationResult

_BATCH_TYPES: dict[BatchTypeName, BatchType] = {
    "settlements": BatchType.SETTLEMENTS,
    "ledger_entries": BatchType.LEDGER_ENTRIES,
}
_BATCH_TYPE_NAMES: dict[BatchType, BatchTypeName] = {
    domain: name for name, domain in _BATCH_TYPES.items()
}


def to_batch_type(name: BatchTypeName) -> BatchType:
    """Domain `BatchType` of the lowercase name used by the API."""
    return _BATCH_TYPES[name]


def to_import_batch_response(result: ImportBatchResult) -> ImportBatchResponse:
    """Response of ``POST /batches``, with the batch type in lowercase."""
    batch = result.batch
    return ImportBatchResponse(
        source=batch.source,
        batch_type=_BATCH_TYPE_NAMES[batch.batch_type],
        content_hash=batch.content_hash,
        created=result.created,
    )


def to_batch_issues_out(issues: tuple[BatchValidationIssue, ...]) -> list[BatchIssueOut]:
    """Items of the ``errors`` extension; issue messages never echo file content (RN-41)."""
    return [
        BatchIssueOut(line=issue.line, field=issue.field, message=issue.message) for issue in issues
    ]


_FEE_RATE_PLACES = Decimal("0.000001")
# Writing the rate with 6 places only appends zeros: a contract never holds more than 6
# (RN-04). `Inexact` is trapped, so this can never become a silent rounding point (RN-03).
# `prec` is explicit so the result does not depend on `decimal.DefaultContext`: a rate is
# below 1 with at most 6 places (NUMERIC(9,6)), so 6 significant digits are enough and 28
# leaves room; a result above `prec` digits would raise `InvalidOperation`, never round.
_EXACT = Context(prec=28, traps=[Inexact, InvalidOperation])


def to_contract(body: ContractIn) -> Contract:
    """Domain `Contract` of a validated ``POST /contracts`` body.

    Amounts and the rate are rebuilt from their texts (never through `float`, RN-01) by the
    parsers the schema already applied. An omitted tolerance is left to the domain default,
    0.00 in the contract currency (RN-05).

    Raises:
        InvalidCurrencyError: If `currency` is not an ISO 4217 code (RN-02).
        InvalidContractError: If the domain rejects the terms (RN-04, RN-05, RN-17).
    """
    currency = body.currency
    fixed_fee = Money(parse_amount(body.fixed_fee, allow_zero=True), currency)
    contract = Contract(
        source=body.source,
        currency=currency,
        fee_rate=parse_fee_rate(body.fee_rate),
        fixed_fee=fixed_fee,
        settlement_days=body.settlement_days,
        date_tolerance_days=body.date_tolerance_days,
        valid_from=parse_iso_date(body.valid_from),
        valid_until=None if body.valid_until is None else parse_iso_date(body.valid_until),
    )
    if body.amount_tolerance is None:
        return contract  # the domain default applies (RN-05)
    tolerance = Money(parse_amount(body.amount_tolerance, allow_zero=True), currency)
    return replace(contract, amount_tolerance=tolerance)  # revalidated by __post_init__


def _money_text(money: Money) -> str:
    # `Money` is always normalized to exactly 2 places; "f" never uses exponent notation.
    return format(money.amount, "f")


def to_contract_response(contract: Contract) -> ContractResponse:
    """Response of a contract: money terms with 2 places, the fee rate with 6 (RN-01, RN-04).

    POST and GET of the same contract give the same JSON, whatever places the rate had when
    it was sent (``0.0199``) or read back from ``NUMERIC(9,6)`` (``0.019900``).
    """
    fee_rate = contract.fee_rate.quantize(
        _FEE_RATE_PLACES, rounding=ROUND_HALF_EVEN, context=_EXACT
    )
    return ContractResponse(
        source=contract.source,
        currency=contract.currency,
        fee_rate=format(fee_rate, "f"),
        fixed_fee=_money_text(contract.fixed_fee),
        amount_tolerance=_money_text(contract.amount_tolerance),
        settlement_days=contract.settlement_days,
        date_tolerance_days=contract.date_tolerance_days,
        valid_from=contract.valid_from,
        valid_until=contract.valid_until,
    )


def to_reference_date(body: ReconciliationIn) -> date:
    """Business date of a validated ``POST /reconciliations`` body (RN-40).

    Rebuilt from the text by the parser the schema already applied, so it is a plain `date`.
    """
    return parse_iso_date(body.reference_date)


def to_reconciled_key_response(reconciled: ReconciledKey) -> ReconciledKeyResponse:
    """One item of the answer of ``POST /reconciliations`` (ADR-0016)."""
    return ReconciledKeyResponse(
        source=reconciled.key.source,
        transaction_id=reconciled.key.transaction_id,
        status=reconciled.status,
        outcome=reconciled.outcome,
    )


def to_reconciliation_result_response(
    result: StoredReconciliationResult,
) -> ReconciliationResultResponse:
    """One item of ``GET /reconciliation-results``, with every field of the result."""
    return ReconciliationResultResponse(
        result_id=result.result_id,
        source=result.key.source,
        transaction_id=result.key.transaction_id,
        status=result.status,
        discrepancies=list(result.discrepancies),
        reference_date=result.reference_date,
        previous_result_id=result.previous_result_id,
    )


def _utc_instant_text(event: AuditEvent) -> str:
    # The format of the canonical JSON (RN-33): `isoformat` always writes 4 year digits and,
    # with ``timespec="microseconds"``, always 6 fraction digits.
    instant = event.occurred_at.astimezone(UTC).replace(tzinfo=None)
    return instant.isoformat(timespec="microseconds") + "Z"


def to_audit_event_response(event: AuditEvent) -> AuditEventResponse:
    """One item of ``GET /audit-events``, with every field of the event (RN-31, RN-33)."""
    return AuditEventResponse(
        event_id=event.event_id,
        event_type=event.event_type,
        entity_type=event.entity_type,
        entity_id=event.entity_id,
        previous_state=event.previous_state,
        new_state=event.new_state,
        reason=event.reason,
        author=event.author,
        occurred_at=_utc_instant_text(event),
        correlation_id=event.correlation_id,
        previous_hash=event.previous_hash,
        hash=event.hash,
    )


def to_audit_chain_verification_response(
    verification: AuditChainVerification,
) -> AuditChainVerificationResponse:
    """Answer of ``GET /audit-events/verification`` (RN-33)."""
    return AuditChainVerificationResponse(
        intact=verification.intact,
        event_id=verification.event_id,
        position=verification.position,
        issue=verification.issue,
    )
