"""SQLAlchemy 2.x models of the financial tables (ADR-0003).

Columns mirror the domain entities `Contract`, `LedgerEntry`, `Settlement` and `Batch`, plus
a surrogate primary key. Integrity rules that matter are also enforced by named database
constraints (skill `padrao-api-persistencia` §2):

- RN-21: ``UNIQUE (source, transaction_id)`` on ledger entries and
  ``UNIQUE (source, settlement_id)`` on settlements;
- RN-41: input amounts ``> 0``; money is ``NUMERIC(18,2)`` and fee rates ``NUMERIC(9,6)``.
  A magnitude above the limit is rejected by the database (``numeric field overflow``),
  never truncated. Extra decimal places, however, are silently rounded by PostgreSQL
  (half away from zero) when coercing to the column typmod, before any CHECK runs:
  ``100.005`` becomes ``100.01``. The RN-01 protection is to write only through the domain
  and `conciliacao.infrastructure.db.mappers`: `Money` rejects more than 2 places and
  `Contract` rejects fee rates with more than 6;
- RN-04/RN-05: ``0 <= fee_rate < 1``, ``fixed_fee >= 0`` and ``amount_tolerance >= 0``;
- RN-17: ``settlement_days >= 0`` and ``date_tolerance_days >= 0``;
- RN-02: ``currency ~ '^[A-Z]{3}$'`` in every table;
- RN-20: ``UNIQUE (content_hash)`` on batches, ``content_hash ~ '^[0-9a-f]{64}$'`` and
  ``batch_type`` restricted to the `BatchType` values;
- RN-34: no foreign key deletes in cascade (there are no foreign keys in these tables);
- RN-22: ``UNIQUE (route, idempotency_key)`` on idempotency keys; key of 1 to 128
  characters from 0x21 to 0x7E; request hash as lowercase SHA-256 hex; only the statuses
  200, 201 and 409 are stored; the response columns are all set or all empty (empty only
  while the claim is pending, inside its transaction);
- RN-30: ``reconciliation_results`` keeps one linear history per key: unique result id, at
  most one first result (``previous_result_id IS NULL``) per key, a previous result that
  exists, is of the same key (composite foreign key, no cascade) and is the previous of a
  single result; discrepancies stored as one text in the fixed `DiscrepancyType` order;
- RN-31/RN-33: ``audit_events`` with event types, entity type and states restricted to the
  enum values, reason required for manual events, non-blank reason and author, hashes as
  lowercase SHA-256 hex, unique ``hash`` and unique ``previous_hash`` (no fork);
- RN-32/RN-34: both tables are append-only: a trigger refuses ``UPDATE``, ``DELETE`` and
  ``TRUNCATE`` (created by the migration only; the ORM metadata does not describe triggers);
- RN-41: ``source``, ``transaction_id`` and ``settlement_id`` have at most 128 characters,
  as a defense behind the boundary validation: ``CHECK (char_length(col) <= 128)``, not
  ``VARCHAR(128)``, which would silently truncate excess trailing spaces instead of
  rejecting them (and silently truncates on an explicit cast).

The constraint SQL is duplicated, on purpose, in the hand-written migrations
``migrations/versions/0001_financial_tables.py``, ``0002_batches.py``,
``0003_identifier_max_length.py``, ``0004_idempotency_keys.py`` and
``0005_results_and_audit_trail.py``; keep them in sync (the offline migration tests compare
every CHECK of these models with the migration SQL).
"""

from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from conciliacao.domain.audit import AuditEntityType, AuditEventType
from conciliacao.domain.batch import BatchType
from conciliacao.domain.entities import MAX_IDENTIFIER_LENGTH
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus

NAMING_CONVENTION = {
    "pk": "pk_%(table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
}
"""Deterministic constraint names, e.g. ``ck_contracts_fee_rate_range``."""

# Storage limits of RN-41 / ADR-0002.
MONEY = Numeric(18, 2, asdecimal=True)
FEE_RATE = Numeric(9, 6, asdecimal=True)
CURRENCY = String(3)

_CURRENCY_FORMAT = "currency ~ '^[A-Z]{3}$'"  # RN-02: format only, case-sensitive
_BATCH_TYPE_VALUES = ", ".join(f"'{member.value}'" for member in BatchType)


def _values(enum: type[Enum]) -> str:
    """The values of `enum` as a SQL list of literals, e.g. ``'A', 'B'``."""
    return ", ".join(f"'{member.value}'" for member in enum)


_STATUS_VALUES = _values(ReconciliationStatus)
DISCREPANCY_SEPARATOR = ","
"""Separator of the discrepancies stored in one text column, in the fixed order (RN-12)."""
# An ordered subset of the discrepancy values, each at most once, joined by ",": the empty
# string, or "," + text that matches one optional ",VALUE" group per value, in order. A
# leading, trailing or doubled "," and a repeated or out-of-order value never match.
_DISCREPANCIES_FORMAT = (
    "discrepancies = '' OR (',' || discrepancies) ~ '^"
    + "".join(f"(,{member.value})?" for member in DiscrepancyType)
    + "$'"
)
_SHA256_HEX = "'^[0-9a-f]{64}$'"
_NOT_BLANK = "'[^[:space:]]'"


def _max_length(column: str) -> CheckConstraint:
    """RN-41: at most 128 characters (code points: ``char_length``), rejected, never cut."""
    return CheckConstraint(
        f"char_length({column}) <= {MAX_IDENTIFIER_LENGTH}", name=f"{column}_max_length"
    )


class Base(DeclarativeBase):
    """Declarative base with the project naming convention."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class ContractModel(Base):
    """Row of ``contracts``: commercial terms of a source for a validity period."""

    __tablename__ = "contracts"
    __table_args__ = (
        CheckConstraint(_CURRENCY_FORMAT, name="currency_iso_4217"),
        CheckConstraint("fee_rate >= 0 AND fee_rate < 1", name="fee_rate_range"),
        CheckConstraint("fixed_fee >= 0", name="fixed_fee_non_negative"),
        CheckConstraint("amount_tolerance >= 0", name="amount_tolerance_non_negative"),
        CheckConstraint("settlement_days >= 0", name="settlement_days_non_negative"),
        CheckConstraint("date_tolerance_days >= 0", name="date_tolerance_days_non_negative"),
        _max_length("source"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    source: Mapped[str] = mapped_column(String)
    currency: Mapped[str] = mapped_column(CURRENCY)
    fee_rate: Mapped[Decimal] = mapped_column(FEE_RATE)
    fixed_fee: Mapped[Decimal] = mapped_column(MONEY)
    amount_tolerance: Mapped[Decimal] = mapped_column(MONEY)
    settlement_days: Mapped[int] = mapped_column(Integer)
    date_tolerance_days: Mapped[int] = mapped_column(Integer)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_until: Mapped[date | None] = mapped_column(Date)


class LedgerEntryModel(Base):
    """Row of ``ledger_entries``: what is expected to be received for a transaction."""

    __tablename__ = "ledger_entries"
    __table_args__ = (
        UniqueConstraint("source", "transaction_id"),
        CheckConstraint(_CURRENCY_FORMAT, name="currency_iso_4217"),
        CheckConstraint("gross_amount > 0", name="gross_amount_positive"),
        _max_length("source"),
        _max_length("transaction_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    source: Mapped[str] = mapped_column(String)
    transaction_id: Mapped[str] = mapped_column(String)
    transaction_date: Mapped[date] = mapped_column(Date)
    gross_amount: Mapped[Decimal] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(CURRENCY)


class SettlementModel(Base):
    """Row of ``settlements``: one statement row actually paid by a source.

    A single `currency` column applies to both `net_amount` and the optional `gross_amount`:
    the domain already requires them to share a currency (RN-02, RN-05).
    """

    __tablename__ = "settlements"
    __table_args__ = (
        UniqueConstraint("source", "settlement_id"),
        CheckConstraint(_CURRENCY_FORMAT, name="currency_iso_4217"),
        CheckConstraint("net_amount > 0", name="net_amount_positive"),
        CheckConstraint("gross_amount IS NULL OR gross_amount > 0", name="gross_amount_positive"),
        _max_length("source"),
        _max_length("transaction_id"),
        _max_length("settlement_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    source: Mapped[str] = mapped_column(String)
    transaction_id: Mapped[str] = mapped_column(String)
    settlement_id: Mapped[str] = mapped_column(String)
    settlement_date: Mapped[date] = mapped_column(Date)
    net_amount: Mapped[Decimal] = mapped_column(MONEY)
    gross_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(CURRENCY)


class BatchModel(Base):
    """Row of ``batches``: one imported batch, identified by its content hash (RN-20).

    ``batch_type`` stores the `BatchType` value; the CHECK lists exactly the enum values.
    """

    __tablename__ = "batches"
    __table_args__ = (
        UniqueConstraint("content_hash"),
        CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="content_hash_sha256_hex"),
        CheckConstraint(f"batch_type IN ({_BATCH_TYPE_VALUES})", name="batch_type_valid"),
        _max_length("source"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    source: Mapped[str] = mapped_column(String)
    batch_type: Mapped[str] = mapped_column(String)
    content_hash: Mapped[str] = mapped_column(String(64))


class IdempotencyKeyModel(Base):
    """Row of ``idempotency_keys``: an ``Idempotency-Key`` of a route and its response (RN-22).

    Inserted as a pending claim (response columns empty) and completed in the same
    transaction, so committed rows always hold a response. ``created_at`` is set by the
    database (``DEFAULT now()``): no clock in the application or the domain. Not a
    financial record; still, keys never expire nor are deleted in the MVP.
    """

    __tablename__ = "idempotency_keys"
    __table_args__ = (
        UniqueConstraint("route", "idempotency_key"),
        CheckConstraint("route ~ '^[A-Z]+ /[!-~]*$'", name="route_format"),
        CheckConstraint(
            "char_length(idempotency_key) BETWEEN 1 AND 128", name="idempotency_key_length"
        ),
        CheckConstraint("idempotency_key ~ '^[!-~]+$'", name="idempotency_key_format"),
        CheckConstraint("request_hash ~ '^[0-9a-f]{64}$'", name="request_hash_sha256_hex"),
        CheckConstraint("response_status IN (200, 201, 409)", name="response_status_stored"),
        CheckConstraint(
            "(response_status IS NULL) = (response_media_type IS NULL) "
            "AND (response_status IS NULL) = (response_body IS NULL)",
            name="response_complete",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    route: Mapped[str] = mapped_column(String)
    idempotency_key: Mapped[str] = mapped_column(String)
    request_hash: Mapped[str] = mapped_column(String(64))
    response_status: Mapped[int | None] = mapped_column(Integer)
    response_media_type: Mapped[str | None] = mapped_column(String)
    response_body: Mapped[bytes | None] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReconciliationResultModel(Base):
    """Row of ``reconciliation_results``: one immutable result of a key (RN-30, RN-32).

    The surrogate ``id`` gives the insertion order: the current result of a key is the row
    with the highest ``id`` of the key. ``discrepancies`` holds the `DiscrepancyType` values in
    their fixed order joined by ``,`` (empty string for none). The history of a key is
    linear, enforced by the constraints below; the append-only trigger lives only in the
    migration.
    """

    __tablename__ = "reconciliation_results"
    __table_args__ = (
        UniqueConstraint("result_id"),
        UniqueConstraint("previous_result_id"),
        # Target of the composite foreign key: the previous result must be of the same key.
        UniqueConstraint("source", "transaction_id", "result_id"),
        ForeignKeyConstraint(
            ["source", "transaction_id", "previous_result_id"],
            [
                "reconciliation_results.source",
                "reconciliation_results.transaction_id",
                "reconciliation_results.result_id",
            ],
            name="fk_reconciliation_results_previous_result",
        ),
        Index(
            "uq_reconciliation_results_first_result_per_key",
            "source",
            "transaction_id",
            unique=True,
            postgresql_where=text("previous_result_id IS NULL"),
        ),
        CheckConstraint(f"status IN ({_STATUS_VALUES})", name="status_valid"),
        CheckConstraint(_DISCREPANCIES_FORMAT, name="discrepancies_canonical"),
        CheckConstraint("previous_result_id <> result_id", name="not_own_previous"),
        _max_length("source"),
        _max_length("transaction_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    result_id: Mapped[UUID] = mapped_column(Uuid)
    source: Mapped[str] = mapped_column(String)
    transaction_id: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)
    discrepancies: Mapped[str] = mapped_column(String)
    reference_date: Mapped[date] = mapped_column(Date)
    previous_result_id: Mapped[UUID | None] = mapped_column(Uuid)


class AuditEventModel(Base):
    """Row of ``audit_events``: one event of the single audit chain (RN-31 to RN-33).

    The surrogate ``id`` gives the insertion order, which is the chain order (appends are
    serialized by ``pg_advisory_xact_lock``). A unique ``previous_hash`` forbids a fork at the
    database level. The append-only trigger lives only in the migration.
    """

    __tablename__ = "audit_events"
    __table_args__ = (
        UniqueConstraint("event_id"),
        UniqueConstraint("hash"),
        UniqueConstraint("previous_hash"),
        CheckConstraint(f"event_type IN ({_values(AuditEventType)})", name="event_type_valid"),
        CheckConstraint(f"entity_type IN ({_values(AuditEntityType)})", name="entity_type_valid"),
        CheckConstraint(f"previous_state IN ({_STATUS_VALUES})", name="previous_state_valid"),
        CheckConstraint(f"new_state IN ({_STATUS_VALUES})", name="new_state_valid"),
        CheckConstraint(f"reason ~ {_NOT_BLANK}", name="reason_not_blank"),
        CheckConstraint(
            f"event_type = '{AuditEventType.TRANSICAO_AUTOMATICA.value}' OR reason IS NOT NULL",
            name="reason_required_for_manual",
        ),
        CheckConstraint(f"author ~ {_NOT_BLANK}", name="author_not_blank"),
        CheckConstraint(f"previous_hash ~ {_SHA256_HEX}", name="previous_hash_sha256_hex"),
        CheckConstraint(f"hash ~ {_SHA256_HEX}", name="hash_sha256_hex"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    event_id: Mapped[UUID] = mapped_column(Uuid)
    event_type: Mapped[str] = mapped_column(String)
    entity_type: Mapped[str] = mapped_column(String)
    entity_id: Mapped[UUID] = mapped_column(Uuid)
    previous_state: Mapped[str | None] = mapped_column(String)
    new_state: Mapped[str] = mapped_column(String)
    reason: Mapped[str | None] = mapped_column(String)
    author: Mapped[str] = mapped_column(String)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    correlation_id: Mapped[UUID] = mapped_column(Uuid)
    previous_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))
