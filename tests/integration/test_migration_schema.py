"""``alembic upgrade head`` on an empty PostgreSQL 17 creates the expected schema.

Rules: RN-21 (unique constraints), RN-02/RN-04/RN-05/RN-17/RN-41 (check constraints),
RN-34 (no cascading deletes, downgrade refused), RN-20 (``batches``: unique content hash,
hash format and batch type checks).
"""

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection, inspect, text

from conciliacao.infrastructure.db.models import Base
from tests.postgres_fixtures import alembic_config

pytestmark = pytest.mark.integration


def test_rn20_rn21_rn41_upgrade_head_creates_the_financial_tables(
    connection: Connection,
) -> None:
    # Act
    tables = set(inspect(connection).get_table_names())
    # Assert
    assert tables == {
        "alembic_version",
        "contracts",
        "ledger_entries",
        "settlements",
        "batches",
        "idempotency_keys",  # RN-22, revision 0004
        "reconciliation_results",  # RN-30, revision 0005
        "audit_events",  # RN-31 to RN-33, revision 0005
    }


@pytest.mark.parametrize(
    ("table", "names"),
    [
        (
            "contracts",
            {
                "ck_contracts_currency_iso_4217",
                "ck_contracts_fee_rate_range",
                "ck_contracts_fixed_fee_non_negative",
                "ck_contracts_amount_tolerance_non_negative",
                "ck_contracts_settlement_days_non_negative",
                "ck_contracts_date_tolerance_days_non_negative",
                "ck_contracts_source_max_length",
            },
        ),
        (
            "ledger_entries",
            {
                "ck_ledger_entries_currency_iso_4217",
                "ck_ledger_entries_gross_amount_positive",
                "ck_ledger_entries_source_max_length",
                "ck_ledger_entries_transaction_id_max_length",
            },
        ),
        (
            "settlements",
            {
                "ck_settlements_currency_iso_4217",
                "ck_settlements_net_amount_positive",
                "ck_settlements_gross_amount_positive",
                "ck_settlements_source_max_length",
                "ck_settlements_transaction_id_max_length",
                "ck_settlements_settlement_id_max_length",
            },
        ),
        (
            "batches",
            {
                "ck_batches_content_hash_sha256_hex",
                "ck_batches_batch_type_valid",
                "ck_batches_source_max_length",
            },
        ),
    ],
)
def test_rn02_rn04_rn05_rn17_rn20_rn41_upgrade_head_creates_named_check_constraints(
    connection: Connection, table: str, names: set[str]
) -> None:
    # Act
    checks = {check["name"] for check in inspect(connection).get_check_constraints(table)}
    # Assert
    assert checks == names


@pytest.mark.parametrize(
    ("table", "expected"),
    [
        ("contracts", []),
        (
            "ledger_entries",
            [("uq_ledger_entries_source_transaction_id", ["source", "transaction_id"])],
        ),
        ("settlements", [("uq_settlements_source_settlement_id", ["source", "settlement_id"])]),
        ("batches", [("uq_batches_content_hash", ["content_hash"])]),
    ],
)
def test_rn20_rn21_upgrade_head_creates_named_unique_constraints(
    connection: Connection, table: str, expected: list[tuple[str, list[str]]]
) -> None:
    # Act
    uniques = [
        (unique["name"], unique["column_names"])
        for unique in inspect(connection).get_unique_constraints(table)
    ]
    # Assert
    assert uniques == expected


def test_rn34_schema_has_no_cascading_delete(connection: Connection) -> None:
    # Act
    cascading = connection.execute(
        text(
            "SELECT constraint_name FROM information_schema.referential_constraints "
            "WHERE delete_rule = 'CASCADE'"
        )
    ).all()
    # Assert
    assert cascading == []


def test_rn21_rn41_models_match_the_migrated_schema(connection: Connection) -> None:
    # Arrange
    context = MigrationContext.configure(connection)
    # Act: what autogenerate would still emit (tables, columns, types, uniques)
    differences = compare_metadata(context, Base.metadata)
    # Assert
    assert differences == []


def test_rn34_downgrade_is_refused_and_keeps_the_schema(
    database_url: str, connection: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", database_url)
    # Act / Assert: the newest revision refuses first (each one refuses; messages differ)
    with pytest.raises(RuntimeError, match=r"Downgrade of revision [0-9]{4} is not supported"):
        command.downgrade(alembic_config(), "base")
    assert {"contracts", "ledger_entries", "settlements", "batches"} <= set(
        inspect(connection).get_table_names()
    )
