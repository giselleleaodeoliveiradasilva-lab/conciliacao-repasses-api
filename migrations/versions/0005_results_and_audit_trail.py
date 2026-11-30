"""Create the reconciliation_results and audit_events tables, append-only (RN-30 to RN-34).

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-30

Hand-written and reviewed, following revisions 0001 to 0004 (ADR-0004, ADR-0014). Every
constraint is named explicitly with ``op.f()``; the names are the ones produced by the naming
convention of `conciliacao.infrastructure.db.models`. Enum values are written here as
literals, so this revision does not change if the enums change later.

``reconciliation_results`` (RN-30): one immutable row per recorded result of a key.

- linear history per key: unique ``result_id``; at most one first result
  (``previous_result_id IS NULL``) per key, by a partial unique index; the previous result
  must exist and be of the same key (composite foreign key to
  ``UNIQUE (source, transaction_id, result_id)``, no cascade, RN-34) and can be the previous
  of a single result (``UNIQUE (previous_result_id)``); a result is never its own previous;
- status in the `ReconciliationStatus` values; discrepancies as one text, the
  `DiscrepancyType` values in their fixed order joined by ``,`` (empty for none), checked by
  a regular expression that accepts only ordered subsets without repetition (RN-12);
- identifiers with at most 128 characters (RN-41).

``audit_events`` (RN-31, RN-33): one row per event of the single global chain.

- event type, entity type and states restricted to the enum values; reason required for
  the manual types (every type but ``TRANSICAO_AUTOMATICA``); reason (when present) and
  author with at least one non-space character;
- ``previous_hash`` and ``hash`` as lowercase SHA-256 hex; ``UNIQUE (hash)`` and
  ``UNIQUE (previous_hash)``: two events can never follow the same event (no fork);
- ``occurred_at TIMESTAMPTZ`` (microseconds, RN-40), ``correlation_id`` and the identifiers
  as ``UUID``.

RN-32 / RN-34: the function ``forbid_append_only_change()`` raises an error and one
statement-level ``BEFORE UPDATE OR DELETE OR TRUNCATE`` trigger per table calls it, so any
such statement is refused, even one matching no row. Tests empty these tables inside a
transaction with ``SET LOCAL session_replication_role = replica`` (ADR-0014).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUSES = "'CONCILIADO', 'DIVERGENTE', 'PENDENTE', 'DUPLICADO'"
_SHA256_HEX = "'^[0-9a-f]{64}$'"
_NOT_BLANK = "'[^[:space:]]'"

_FORBID_FUNCTION = """
CREATE FUNCTION forbid_append_only_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% on table % is not allowed: append-only (RN-32, RN-34)',
        TG_OP, TG_TABLE_NAME;
END;
$$
"""


def _append_only_trigger(table: str) -> str:
    return (
        f"CREATE TRIGGER {table}_append_only "
        f"BEFORE UPDATE OR DELETE OR TRUNCATE ON {table} "
        "FOR EACH STATEMENT EXECUTE FUNCTION forbid_append_only_change()"
    )


def upgrade() -> None:
    op.create_table(
        "reconciliation_results",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("result_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("transaction_id", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("discrepancies", sa.String(), nullable=False),
        sa.Column("reference_date", sa.Date(), nullable=False),
        sa.Column("previous_result_id", sa.Uuid(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reconciliation_results")),
        sa.UniqueConstraint("result_id", name=op.f("uq_reconciliation_results_result_id")),
        sa.UniqueConstraint(
            "previous_result_id", name=op.f("uq_reconciliation_results_previous_result_id")
        ),
        sa.UniqueConstraint(
            "source",
            "transaction_id",
            "result_id",
            name=op.f("uq_reconciliation_results_source_transaction_id_result_id"),
        ),
        sa.ForeignKeyConstraint(
            ["source", "transaction_id", "previous_result_id"],
            [
                "reconciliation_results.source",
                "reconciliation_results.transaction_id",
                "reconciliation_results.result_id",
            ],
            name=op.f("fk_reconciliation_results_previous_result"),
        ),
        sa.CheckConstraint(
            f"status IN ({_STATUSES})", name=op.f("ck_reconciliation_results_status_valid")
        ),
        sa.CheckConstraint(
            "discrepancies = '' OR (',' || discrepancies) ~ "
            "'^(,VALOR)?(,PRAZO)?(,MOEDA)?(,ORFAO_INTERNO)?(,ORFAO_EXTERNO)?(,DUPLICIDADE)?$'",
            name=op.f("ck_reconciliation_results_discrepancies_canonical"),
        ),
        sa.CheckConstraint(
            "previous_result_id <> result_id",
            name=op.f("ck_reconciliation_results_not_own_previous"),
        ),
        sa.CheckConstraint(
            "char_length(source) <= 128", name=op.f("ck_reconciliation_results_source_max_length")
        ),
        sa.CheckConstraint(
            "char_length(transaction_id) <= 128",
            name=op.f("ck_reconciliation_results_transaction_id_max_length"),
        ),
    )
    op.create_index(
        op.f("uq_reconciliation_results_first_result_per_key"),
        "reconciliation_results",
        ["source", "transaction_id"],
        unique=True,
        postgresql_where=sa.text("previous_result_id IS NULL"),
    )

    op.create_table(
        "audit_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(), nullable=False),
        sa.Column("entity_type", sa.String(), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("previous_state", sa.String(), nullable=True),
        sa.Column("new_state", sa.String(), nullable=False),
        sa.Column("reason", sa.String(), nullable=True),
        sa.Column("author", sa.String(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("correlation_id", sa.Uuid(), nullable=False),
        sa.Column("previous_hash", sa.String(64), nullable=False),
        sa.Column("hash", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_events")),
        sa.UniqueConstraint("event_id", name=op.f("uq_audit_events_event_id")),
        sa.UniqueConstraint("hash", name=op.f("uq_audit_events_hash")),
        sa.UniqueConstraint("previous_hash", name=op.f("uq_audit_events_previous_hash")),
        sa.CheckConstraint(
            "event_type IN ('TRANSICAO_AUTOMATICA', 'AJUSTE', 'RESOLUCAO', 'ESTORNO')",
            name=op.f("ck_audit_events_event_type_valid"),
        ),
        sa.CheckConstraint(
            "entity_type IN ('RESULTADO_CONCILIACAO')",
            name=op.f("ck_audit_events_entity_type_valid"),
        ),
        sa.CheckConstraint(
            f"previous_state IN ({_STATUSES})", name=op.f("ck_audit_events_previous_state_valid")
        ),
        sa.CheckConstraint(
            f"new_state IN ({_STATUSES})", name=op.f("ck_audit_events_new_state_valid")
        ),
        sa.CheckConstraint(f"reason ~ {_NOT_BLANK}", name=op.f("ck_audit_events_reason_not_blank")),
        sa.CheckConstraint(
            "event_type = 'TRANSICAO_AUTOMATICA' OR reason IS NOT NULL",
            name=op.f("ck_audit_events_reason_required_for_manual"),
        ),
        sa.CheckConstraint(f"author ~ {_NOT_BLANK}", name=op.f("ck_audit_events_author_not_blank")),
        sa.CheckConstraint(
            f"previous_hash ~ {_SHA256_HEX}", name=op.f("ck_audit_events_previous_hash_sha256_hex")
        ),
        sa.CheckConstraint(f"hash ~ {_SHA256_HEX}", name=op.f("ck_audit_events_hash_sha256_hex")),
    )

    op.execute(_FORBID_FUNCTION)
    op.execute(_append_only_trigger("reconciliation_results"))
    op.execute(_append_only_trigger("audit_events"))


def downgrade() -> None:
    """Refuse to revert: it would destroy results and the audit trail (RN-32, RN-34)."""
    raise RuntimeError(
        "Downgrade of revision 0005 is not supported: it would destroy financial records "
        "(reconciliation results and audit events), which are never physically deleted "
        "(RN-34). Write a forward migration instead."
    )
