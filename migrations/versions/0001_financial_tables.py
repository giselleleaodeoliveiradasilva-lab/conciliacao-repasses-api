"""Create the financial tables: contracts, ledger_entries and settlements.

Revision ID: 0001
Revises:
Create Date: 2026-11-28

Hand-written and reviewed. Every constraint is named explicitly with ``op.f()`` (final
names, not re-templated by the naming convention of the target metadata); the names are
the ones produced by the `conciliacao.infrastructure.db.models` naming convention:

- RN-21: unique ``(source, transaction_id)`` / ``(source, settlement_id)``;
- RN-41: positive input amounts; ``NUMERIC(18,2)`` money and ``NUMERIC(9,6)`` fee rates;
- RN-04/RN-05: fee rate in ``[0, 1)``, non-negative fixed fee and amount tolerance;
- RN-17: non-negative day counts;
- RN-02: ``currency ~ '^[A-Z]{3}$'``;
- RN-34: no foreign keys, hence no ``ON DELETE CASCADE``.

By decision of the product owner this revision has no ``CHECK (valid_from <= valid_until)``
and no exclusion constraint against overlapping contracts (RN-06 is enforced by the domain,
which raises `AmbiguousContractError`).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CURRENCY_FORMAT = "currency ~ '^[A-Z]{3}$'"


def _money(name: str, *, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, sa.Numeric(18, 2), nullable=nullable)


def _surrogate_key() -> sa.Column[object]:
    return sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "contracts",
        _surrogate_key(),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("fee_rate", sa.Numeric(9, 6), nullable=False),
        _money("fixed_fee"),
        _money("amount_tolerance"),
        sa.Column("settlement_days", sa.Integer(), nullable=False),
        sa.Column("date_tolerance_days", sa.Integer(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contracts")),
        sa.CheckConstraint(_CURRENCY_FORMAT, name=op.f("ck_contracts_currency_iso_4217")),
        sa.CheckConstraint(
            "fee_rate >= 0 AND fee_rate < 1", name=op.f("ck_contracts_fee_rate_range")
        ),
        sa.CheckConstraint("fixed_fee >= 0", name=op.f("ck_contracts_fixed_fee_non_negative")),
        sa.CheckConstraint(
            "amount_tolerance >= 0", name=op.f("ck_contracts_amount_tolerance_non_negative")
        ),
        sa.CheckConstraint(
            "settlement_days >= 0", name=op.f("ck_contracts_settlement_days_non_negative")
        ),
        sa.CheckConstraint(
            "date_tolerance_days >= 0", name=op.f("ck_contracts_date_tolerance_days_non_negative")
        ),
    )
    op.create_table(
        "ledger_entries",
        _surrogate_key(),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("transaction_id", sa.String(), nullable=False),
        sa.Column("transaction_date", sa.Date(), nullable=False),
        _money("gross_amount"),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ledger_entries")),
        sa.UniqueConstraint(
            "source", "transaction_id", name=op.f("uq_ledger_entries_source_transaction_id")
        ),
        sa.CheckConstraint(_CURRENCY_FORMAT, name=op.f("ck_ledger_entries_currency_iso_4217")),
        sa.CheckConstraint(
            "gross_amount > 0", name=op.f("ck_ledger_entries_gross_amount_positive")
        ),
    )
    op.create_table(
        "settlements",
        _surrogate_key(),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("transaction_id", sa.String(), nullable=False),
        sa.Column("settlement_id", sa.String(), nullable=False),
        sa.Column("settlement_date", sa.Date(), nullable=False),
        _money("net_amount"),
        _money("gross_amount", nullable=True),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_settlements")),
        sa.UniqueConstraint(
            "source", "settlement_id", name=op.f("uq_settlements_source_settlement_id")
        ),
        sa.CheckConstraint(_CURRENCY_FORMAT, name=op.f("ck_settlements_currency_iso_4217")),
        sa.CheckConstraint("net_amount > 0", name=op.f("ck_settlements_net_amount_positive")),
        sa.CheckConstraint(
            "gross_amount IS NULL OR gross_amount > 0",
            name=op.f("ck_settlements_gross_amount_positive"),
        ),
    )


def downgrade() -> None:
    """Refuse to revert: dropping these tables would destroy financial records (RN-34)."""
    raise RuntimeError(
        "Downgrade of revision 0001 is not supported: it would destroy financial records "
        "(contracts, ledger entries and settlements), which are never physically deleted "
        "(RN-34). Restore a backup or write a forward migration instead."
    )
