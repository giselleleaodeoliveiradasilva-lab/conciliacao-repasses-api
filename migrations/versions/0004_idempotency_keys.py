"""Create the idempotency_keys table (RN-22).

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-30

Hand-written and reviewed, following revisions 0001 to 0003 (ADR-0013). Every constraint is
named explicitly with ``op.f()``; the names are the ones produced by the naming convention of
`conciliacao.infrastructure.db.models`:

- RN-22: ``UNIQUE (route, idempotency_key)``, one key per route; it is what makes a
  concurrent request with the same key wait for the first one
  (``INSERT ... ON CONFLICT DO NOTHING``);
- RN-22: key of 1 to 128 characters (``char_length``, code points) from ``!`` (0x21) to
  ``~`` (0x7E), so no space; ``route`` as ``METHOD /path``; request hash as lowercase
  SHA-256 hex; only the statuses 200, 201 and 409 are stored; the three response columns are
  all set or all empty (empty only while the claim is pending, inside its transaction);
- ``created_at`` is ``TIMESTAMPTZ DEFAULT now()`` (RN-40): the instant comes from the
  database, so neither the domain nor the application reads a clock;
- no foreign keys, hence no ``ON DELETE CASCADE``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "idempotency_keys",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("route", sa.String(), nullable=False),
        sa.Column("idempotency_key", sa.String(), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("response_media_type", sa.String(), nullable=True),
        sa.Column("response_body", sa.LargeBinary(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_idempotency_keys")),
        sa.UniqueConstraint(
            "route", "idempotency_key", name=op.f("uq_idempotency_keys_route_idempotency_key")
        ),
        sa.CheckConstraint(
            "route ~ '^[A-Z]+ /[!-~]*$'", name=op.f("ck_idempotency_keys_route_format")
        ),
        sa.CheckConstraint(
            "char_length(idempotency_key) BETWEEN 1 AND 128",
            name=op.f("ck_idempotency_keys_idempotency_key_length"),
        ),
        sa.CheckConstraint(
            "idempotency_key ~ '^[!-~]+$'",
            name=op.f("ck_idempotency_keys_idempotency_key_format"),
        ),
        sa.CheckConstraint(
            "request_hash ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_idempotency_keys_request_hash_sha256_hex"),
        ),
        sa.CheckConstraint(
            "response_status IN (200, 201, 409)",
            name=op.f("ck_idempotency_keys_response_status_stored"),
        ),
        sa.CheckConstraint(
            "(response_status IS NULL) = (response_media_type IS NULL) "
            "AND (response_status IS NULL) = (response_body IS NULL)",
            name=op.f("ck_idempotency_keys_response_complete"),
        ),
    )


def downgrade() -> None:
    """Refuse to revert, as every revision of the schema (RN-22, RN-34, ADR-0008)."""
    raise RuntimeError(
        "Downgrade of revision 0004 is not supported: dropping the idempotency keys would let "
        "a request already answered run its effect again (RN-22: keys never expire nor are "
        "deleted). Write a forward migration instead."
    )
