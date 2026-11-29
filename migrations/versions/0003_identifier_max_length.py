"""Limit identifiers to 128 characters in every table (RN-41).

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-29

Hand-written and reviewed, following revisions 0001 and 0002. RN-41 limits ``source``,
``transaction_id`` and ``settlement_id`` to 128 characters, validated at the boundary (CSV
reader, API) and here as a defense, on every column that holds them:
``contracts.source``, ``ledger_entries.source/transaction_id``,
``settlements.source/transaction_id/settlement_id`` and ``batches.source``.

``CHECK (char_length(col) <= 128)`` instead of ``VARCHAR(128)``: PostgreSQL rejects a
longer value for ``VARCHAR(n)`` except when the excess characters are all spaces, which are
then **silently truncated** (and an explicit cast to ``VARCHAR(n)`` truncates anything).
Identifiers are stored exactly as given (RN-20, RN-41), so a value is rejected, never cut.
``char_length`` counts characters (code points), like the boundary validation, not bytes.
The column types stay ``VARCHAR`` (no table rewrite). Adding the constraints fails if a
stored value is already longer, instead of hiding it.

Constraint names are explicit with ``op.f()`` and match the naming convention of
`conciliacao.infrastructure.db.models` (``ck_<table>_<column>_max_length``); the limit is a
literal here, so the revision does not change if the constant changes later.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IDENTIFIER_COLUMNS: tuple[tuple[str, str], ...] = (
    ("contracts", "source"),
    ("ledger_entries", "source"),
    ("ledger_entries", "transaction_id"),
    ("settlements", "source"),
    ("settlements", "transaction_id"),
    ("settlements", "settlement_id"),
    ("batches", "source"),
)


def upgrade() -> None:
    for table, column in _IDENTIFIER_COLUMNS:
        op.create_check_constraint(
            op.f(f"ck_{table}_{column}_max_length"), table, f"char_length({column}) <= 128"
        )


def downgrade() -> None:
    """Refuse to revert, as every revision of the financial schema (RN-34, ADR-0008)."""
    raise RuntimeError(
        "Downgrade of revision 0003 is not supported: the financial schema is only moved "
        "forward (RN-34, ADR-0008); dropping the identifier limits of RN-41 would let records "
        "that the boundary rejects into the database. Write a forward migration instead."
    )
