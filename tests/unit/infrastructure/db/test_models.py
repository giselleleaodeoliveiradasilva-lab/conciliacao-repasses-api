"""Unit tests for the SQLAlchemy model metadata (no database).

Rules: RN-41 (NUMERIC(18,2) for amounts, NUMERIC(9,6) for fee rates), RN-21 (named unique
constraints), RN-02/RN-04/RN-05/RN-17/RN-41 (named check constraints), RN-34 (no cascading
deletes), RN-20 (``batches``: unique content hash, hash format and batch type checks).
"""

import pytest
from sqlalchemy import CheckConstraint, Numeric, Table, UniqueConstraint

from conciliacao.infrastructure.db.models import Base


def _table(name: str) -> Table:
    return Base.metadata.tables[name]


def test_rn20_rn21_rn41_metadata_declares_only_the_financial_tables() -> None:
    # Act
    names = set(Base.metadata.tables)
    # Assert
    assert names == {
        "contracts",
        "ledger_entries",
        "settlements",
        "batches",
        "idempotency_keys",
        "reconciliation_results",  # RN-30, revision 0005
        "audit_events",  # RN-31 to RN-33, revision 0005
    }


@pytest.mark.parametrize(
    ("table", "column", "precision", "scale"),
    [
        ("contracts", "fee_rate", 9, 6),
        ("contracts", "fixed_fee", 18, 2),
        ("contracts", "amount_tolerance", 18, 2),
        ("ledger_entries", "gross_amount", 18, 2),
        ("settlements", "net_amount", 18, 2),
        ("settlements", "gross_amount", 18, 2),
    ],
)
def test_rn41_monetary_and_rate_columns_use_fixed_numeric_storage(
    table: str, column: str, precision: int, scale: int
) -> None:
    # Act
    column_type = _table(table).c[column].type
    # Assert
    assert isinstance(column_type, Numeric)
    assert (column_type.precision, column_type.scale, column_type.asdecimal) == (
        precision,
        scale,
        True,
    )


@pytest.mark.parametrize(
    ("table", "nullable_columns"),
    [
        ("contracts", {"valid_until"}),
        ("ledger_entries", set()),
        ("settlements", {"gross_amount"}),
        ("batches", set()),
    ],
)
def test_rn05_rn06_only_optional_domain_fields_are_nullable(
    table: str, nullable_columns: set[str]
) -> None:
    # Act
    nullable = {column.name for column in _table(table).columns if column.nullable}
    # Assert
    assert nullable == nullable_columns


@pytest.mark.parametrize(
    ("table", "name", "columns"),
    [
        ("ledger_entries", "uq_ledger_entries_source_transaction_id", ["source", "transaction_id"]),
        ("settlements", "uq_settlements_source_settlement_id", ["source", "settlement_id"]),
        ("batches", "uq_batches_content_hash", ["content_hash"]),
    ],
)
def test_rn20_rn21_unique_constraints_are_named(table: str, name: str, columns: list[str]) -> None:
    # Act
    uniques = {
        constraint.name: [column.name for column in constraint.columns]
        for constraint in _table(table).constraints
        if isinstance(constraint, UniqueConstraint)
    }
    # Assert
    assert uniques == {name: columns}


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
def test_rn02_rn04_rn05_rn17_rn20_rn41_check_constraints_are_named(
    table: str, names: set[str]
) -> None:
    # Act
    checks = {
        str(constraint.name)
        for constraint in _table(table).constraints
        if isinstance(constraint, CheckConstraint)
    }
    # Assert
    assert checks == names


@pytest.mark.parametrize("table", ["contracts", "ledger_entries", "settlements", "batches"])
def test_rn34_no_foreign_key_deletes_in_cascade(table: str) -> None:
    # Act
    on_delete = {fk.ondelete for fk in _table(table).foreign_keys}
    # Assert: no FK at all in this increment, hence nothing can cascade
    assert on_delete == set()


def test_rn20_batch_type_check_lists_exactly_the_enum_values() -> None:
    # Arrange
    (check,) = (
        constraint
        for constraint in _table("batches").constraints
        if isinstance(constraint, CheckConstraint)
        and constraint.name == "ck_batches_batch_type_valid"
    )
    # Act / Assert: a new BatchType member must also reach the database check
    assert str(check.sqltext) == "batch_type IN ('SETTLEMENTS', 'LEDGER_ENTRIES')"


# ---------------------------------------------------------------- idempotency_keys (RN-22)


def test_rn22_idempotency_keys_constraints_are_named() -> None:
    # Act
    table = _table("idempotency_keys")
    checks = {
        str(constraint.name)
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }
    uniques = {
        constraint.name: [column.name for column in constraint.columns]
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    # Assert
    assert checks == {
        "ck_idempotency_keys_route_format",
        "ck_idempotency_keys_idempotency_key_length",
        "ck_idempotency_keys_idempotency_key_format",
        "ck_idempotency_keys_request_hash_sha256_hex",
        "ck_idempotency_keys_response_status_stored",
        "ck_idempotency_keys_response_complete",
    }
    assert uniques == {"uq_idempotency_keys_route_idempotency_key": ["route", "idempotency_key"]}


def test_rn22_only_the_response_of_a_pending_claim_is_nullable() -> None:
    # Act
    nullable = {c.name for c in _table("idempotency_keys").columns if c.nullable}
    # Assert: filled in the same transaction as the claim, before the commit
    assert nullable == {"response_status", "response_media_type", "response_body"}


def test_rn22_idempotency_keys_has_no_foreign_key() -> None:
    # Assert
    assert _table("idempotency_keys").foreign_keys == set()
