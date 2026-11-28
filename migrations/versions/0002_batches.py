"""Create the batches table (RN-20).

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-28

Hand-written and reviewed, following revision 0001. Every constraint is named explicitly
with ``op.f()``; the names are the ones produced by the naming convention of
`conciliacao.infrastructure.db.models`:

- RN-20 / ADR-0005: ``UNIQUE (content_hash)``, one batch per content hash;
- RN-20: ``content_hash ~ '^[0-9a-f]{64}$'`` (lowercase SHA-256 hex digest) and
  ``batch_type IN ('SETTLEMENTS', 'LEDGER_ENTRIES')`` (the `BatchType` values, written
  here as literals so that the revision does not change if the enum changes later);
- RN-34: no foreign keys, hence no ``ON DELETE CASCADE``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "batches",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("batch_type", sa.String(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_batches")),
        sa.UniqueConstraint("content_hash", name=op.f("uq_batches_content_hash")),
        sa.CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'", name=op.f("ck_batches_content_hash_sha256_hex")
        ),
        sa.CheckConstraint(
            "batch_type IN ('SETTLEMENTS', 'LEDGER_ENTRIES')",
            name=op.f("ck_batches_batch_type_valid"),
        ),
    )


def downgrade() -> None:
    """Refuse to revert: dropping the table would destroy financial records (RN-34)."""
    raise RuntimeError(
        "Downgrade of revision 0002 is not supported: it would destroy financial records "
        "(batches), which are never physically deleted (RN-34). Restore a backup or write a "
        "forward migration instead."
    )
