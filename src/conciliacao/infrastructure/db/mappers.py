"""Explicit mappers between domain entities and ORM models (skill `padrao-api-persistencia` §2).

Domain -> model copies every field; ``Money`` is split into its amount and the row currency.
Model -> domain always goes through the domain constructors (``Money``, ``Contract``,
``LedgerEntry``, ``Settlement``, ``Batch``, ``StoredReconciliationResult``, ``AuditEvent``), so
rows are revalidated on the way back (RN-01, RN-02, RN-04, RN-30, RN-31, RN-41) and a row that
the domain would reject raises the domain error instead of producing an invalid entity.

Amounts loaded from ``NUMERIC(18,2)`` keep exactly 2 places and fee rates from
``NUMERIC(9,6)`` keep 6 places (``0.0199`` comes back as ``0.019900``); both are accepted by
the domain without any rounding (RN-01, RN-04).
"""

from enum import Enum

from conciliacao.domain.audit import AuditEntityType, AuditEvent, AuditEventType
from conciliacao.domain.batch import Batch, BatchType
from conciliacao.domain.contract import Contract
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import (
    DomainError,
    InvalidAuditEventError,
    InvalidBatchError,
    InvalidReconciliationResultError,
)
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.money import Money
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus
from conciliacao.domain.stored_result import StoredReconciliationResult
from conciliacao.infrastructure.db.models import (
    DISCREPANCY_SEPARATOR,
    AuditEventModel,
    BatchModel,
    ContractModel,
    LedgerEntryModel,
    ReconciliationResultModel,
    SettlementModel,
)


def contract_to_model(contract: Contract) -> ContractModel:
    """Map a `Contract` to a new, not yet persisted, `ContractModel`.

    The amount tolerance is always stored, including the 0.00 default (RN-05).
    """
    return ContractModel(
        source=contract.source,
        currency=contract.currency,
        fee_rate=contract.fee_rate,
        fixed_fee=contract.fixed_fee.amount,
        amount_tolerance=contract.amount_tolerance.amount,
        settlement_days=contract.settlement_days,
        date_tolerance_days=contract.date_tolerance_days,
        valid_from=contract.valid_from,
        valid_until=contract.valid_until,
    )


def contract_from_model(model: ContractModel) -> Contract:
    """Rebuild a `Contract` from a `ContractModel`, revalidating it.

    Raises:
        DomainError: Any error raised by the `Money` or `Contract` constructors, e.g.
            `InvalidCurrencyError`, `InvalidFeeRateError` or `InvalidContractError`.
    """
    return Contract(
        source=model.source,
        currency=model.currency,
        fee_rate=model.fee_rate,
        fixed_fee=Money(model.fixed_fee, model.currency),
        settlement_days=model.settlement_days,
        date_tolerance_days=model.date_tolerance_days,
        valid_from=model.valid_from,
        valid_until=model.valid_until,
        amount_tolerance=Money(model.amount_tolerance, model.currency),
    )


def ledger_entry_to_model(entry: LedgerEntry) -> LedgerEntryModel:
    """Map a `LedgerEntry` to a new, not yet persisted, `LedgerEntryModel`."""
    return LedgerEntryModel(
        source=entry.source,
        transaction_id=entry.transaction_id,
        transaction_date=entry.transaction_date,
        gross_amount=entry.gross_amount.amount,
        currency=entry.gross_amount.currency,
    )


def ledger_entry_from_model(model: LedgerEntryModel) -> LedgerEntry:
    """Rebuild a `LedgerEntry` from a `LedgerEntryModel`, revalidating it.

    Raises:
        DomainError: Any error raised by the `Money` or `LedgerEntry` constructors.
    """
    return LedgerEntry(
        source=model.source,
        transaction_id=model.transaction_id,
        transaction_date=model.transaction_date,
        gross_amount=Money(model.gross_amount, model.currency),
    )


def settlement_to_model(settlement: Settlement) -> SettlementModel:
    """Map a `Settlement` to a new, not yet persisted, `SettlementModel`.

    The single `currency` column holds the currency shared by net and gross amounts, which
    the domain guarantees to be equal (RN-02).
    """
    gross = settlement.gross_amount
    return SettlementModel(
        source=settlement.source,
        transaction_id=settlement.transaction_id,
        settlement_id=settlement.settlement_id,
        settlement_date=settlement.settlement_date,
        net_amount=settlement.net_amount.amount,
        gross_amount=None if gross is None else gross.amount,
        currency=settlement.net_amount.currency,
    )


def settlement_from_model(model: SettlementModel) -> Settlement:
    """Rebuild a `Settlement` from a `SettlementModel`, revalidating it.

    A ``NULL`` gross amount means the source did not inform it (RN-05).

    Raises:
        DomainError: Any error raised by the `Money` or `Settlement` constructors.
    """
    return Settlement(
        source=model.source,
        transaction_id=model.transaction_id,
        settlement_id=model.settlement_id,
        settlement_date=model.settlement_date,
        net_amount=Money(model.net_amount, model.currency),
        gross_amount=(
            None if model.gross_amount is None else Money(model.gross_amount, model.currency)
        ),
    )


def batch_to_model(batch: Batch) -> BatchModel:
    """Map a `Batch` to a new, not yet persisted, `BatchModel` (type stored as its value)."""
    return BatchModel(
        source=batch.source,
        batch_type=batch.batch_type.value,
        content_hash=batch.content_hash,
    )


def batch_from_model(model: BatchModel) -> Batch:
    """Rebuild a `Batch` from a `BatchModel`, revalidating it (RN-20).

    Raises:
        InvalidBatchError: If the stored type is not a `BatchType` value, or any error
            raised by the `Batch` constructor (blank source, malformed hash).
    """
    try:
        batch_type = BatchType(model.batch_type)
    except ValueError as error:
        raise InvalidBatchError(
            f"batch_type must be a BatchType value, got {model.batch_type!r}"
        ) from error
    return Batch(source=model.source, batch_type=batch_type, content_hash=model.content_hash)


def _member[E: Enum](enum: type[E], value: str, field: str, error: type[DomainError]) -> E:
    """The member of `enum` with `value`, or `error` naming `field` (rows are revalidated)."""
    try:
        return enum(value)
    except ValueError as cause:
        raise error(f"{field} must be a {enum.__name__} value, got {value!r}") from cause


def stored_result_to_model(result: StoredReconciliationResult) -> ReconciliationResultModel:
    """Map a `StoredReconciliationResult` to a new, not yet persisted, model (RN-30).

    The discrepancies, already in the fixed order (RN-12), are stored as one text joined by
    ``,``; no discrepancy is the empty string.
    """
    return ReconciliationResultModel(
        result_id=result.result_id,
        source=result.key.source,
        transaction_id=result.key.transaction_id,
        status=result.status.value,
        discrepancies=DISCREPANCY_SEPARATOR.join(kind.value for kind in result.discrepancies),
        reference_date=result.reference_date,
        previous_result_id=result.previous_result_id,
    )


def stored_result_from_model(model: ReconciliationResultModel) -> StoredReconciliationResult:
    """Rebuild a `StoredReconciliationResult` from its row, revalidating it (RN-30).

    Raises:
        InvalidReconciliationResultError: A stored value is not an enum value, or any error
            of the `StoredReconciliationResult` constructor.
    """
    error = InvalidReconciliationResultError
    discrepancies = tuple(
        _member(DiscrepancyType, value, "discrepancies", error)
        for value in (
            model.discrepancies.split(DISCREPANCY_SEPARATOR) if model.discrepancies else ()
        )
    )
    return StoredReconciliationResult(
        result_id=model.result_id,
        key=MatchKey(model.source, model.transaction_id),
        status=_member(ReconciliationStatus, model.status, "status", error),
        discrepancies=discrepancies,
        reference_date=model.reference_date,
        previous_result_id=model.previous_result_id,
    )


def audit_event_to_model(event: AuditEvent) -> AuditEventModel:
    """Map an `AuditEvent` to a new, not yet persisted, `AuditEventModel` (RN-31, RN-33).

    Enums are stored as their values; the instant, already in UTC, as ``TIMESTAMPTZ``.
    """
    return AuditEventModel(
        event_id=event.event_id,
        event_type=event.event_type.value,
        entity_type=event.entity_type.value,
        entity_id=event.entity_id,
        previous_state=None if event.previous_state is None else event.previous_state.value,
        new_state=event.new_state.value,
        reason=event.reason,
        author=event.author,
        occurred_at=event.occurred_at,
        correlation_id=event.correlation_id,
        previous_hash=event.previous_hash,
        hash=event.hash,
    )


def audit_event_from_model(model: AuditEventModel) -> AuditEvent:
    """Rebuild an `AuditEvent` from its row, revalidating it (RN-31, RN-40).

    The driver returns the instant in the session time zone; the domain converts it to the
    same instant in UTC, so the canonical JSON and the hash do not depend on it (RN-33).

    Raises:
        InvalidAuditEventError: A stored value is not an enum value, or any error of the
            `AuditEvent` constructor.
    """
    error = InvalidAuditEventError
    previous_state = model.previous_state
    return AuditEvent(
        event_id=model.event_id,
        event_type=_member(AuditEventType, model.event_type, "event_type", error),
        entity_type=_member(AuditEntityType, model.entity_type, "entity_type", error),
        entity_id=model.entity_id,
        previous_state=(
            None
            if previous_state is None
            else _member(ReconciliationStatus, previous_state, "previous_state", error)
        ),
        new_state=_member(ReconciliationStatus, model.new_state, "new_state", error),
        reason=model.reason,
        author=model.author,
        occurred_at=model.occurred_at,
        correlation_id=model.correlation_id,
        previous_hash=model.previous_hash,
        hash=model.hash,
    )
