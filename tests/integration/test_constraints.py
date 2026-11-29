"""Each database constraint rejects what it must and accepts the limit values.

Rules: RN-02 (currency format), RN-04/RN-05 (contract terms), RN-17 (day counts),
RN-21 (uniqueness), RN-41 (positive amounts and NUMERIC(18,2) never truncated; identifiers
up to 128 characters).
"""

from datetime import date
from decimal import Decimal

import psycopg.errors
import pytest
from sqlalchemy import Connection, Table, func, insert, select
from sqlalchemy.exc import DataError, IntegrityError

from conciliacao.infrastructure.db.models import (
    BatchModel,
    ContractModel,
    LedgerEntryModel,
    SettlementModel,
)

pytestmark = pytest.mark.integration

_TABLES: dict[str, Table] = {
    "contracts": ContractModel.__table__,  # type: ignore[dict-item]
    "ledger_entries": LedgerEntryModel.__table__,  # type: ignore[dict-item]
    "settlements": SettlementModel.__table__,  # type: ignore[dict-item]
    "batches": BatchModel.__table__,  # type: ignore[dict-item]
}

_VALID_ROWS: dict[str, dict[str, object]] = {
    "contracts": {
        "source": "ACQUIRER_A",
        "currency": "BRL",
        "fee_rate": Decimal("0.0199"),
        "fixed_fee": Decimal("0.50"),
        "amount_tolerance": Decimal("0.00"),
        "settlement_days": 2,
        "date_tolerance_days": 1,
        "valid_from": date(2026, 1, 1),
        "valid_until": None,
    },
    "ledger_entries": {
        "source": "ACQUIRER_A",
        "transaction_id": "TX-1",
        "transaction_date": date(2026, 3, 10),
        "gross_amount": Decimal("100.00"),
        "currency": "BRL",
    },
    "settlements": {
        "source": "ACQUIRER_A",
        "transaction_id": "TX-1",
        "settlement_id": "ST-1",
        "settlement_date": date(2026, 3, 12),
        "net_amount": Decimal("97.51"),
        "gross_amount": None,
        "currency": "BRL",
    },
    "batches": {
        "source": "ACQUIRER_A",
        "batch_type": "SETTLEMENTS",
        "content_hash": "a2a653d2e232d14c8dfe8f9957077664ea1c24c9473f816b8c7bdb0b6e1f1248",
    },
}


def _insert(connection: Connection, table: str, **overrides: object) -> None:
    connection.execute(insert(_TABLES[table]).values({**_VALID_ROWS[table], **overrides}))


def _count(connection: Connection, table: str) -> int:
    return connection.execute(select(func.count()).select_from(_TABLES[table])).scalar_one()


def _violated_constraint(error: IntegrityError) -> str | None:
    assert isinstance(error.orig, psycopg.errors.IntegrityError)
    return error.orig.diag.constraint_name


# ---------------------------------------------------------------- CHECK


@pytest.mark.parametrize(
    ("table", "column", "value", "constraint"),
    [
        # RN-04: 0 <= fee_rate < 1
        ("contracts", "fee_rate", Decimal("1"), "ck_contracts_fee_rate_range"),
        ("contracts", "fee_rate", Decimal("-0.000001"), "ck_contracts_fee_rate_range"),
        # RN-04 / RN-05: non-negative money terms
        ("contracts", "fixed_fee", Decimal("-0.01"), "ck_contracts_fixed_fee_non_negative"),
        (
            "contracts",
            "amount_tolerance",
            Decimal("-0.01"),
            "ck_contracts_amount_tolerance_non_negative",
        ),
        # RN-17: non-negative day counts
        ("contracts", "settlement_days", -1, "ck_contracts_settlement_days_non_negative"),
        ("contracts", "date_tolerance_days", -1, "ck_contracts_date_tolerance_days_non_negative"),
        # RN-41: positive input amounts
        ("ledger_entries", "gross_amount", Decimal("0"), "ck_ledger_entries_gross_amount_positive"),
        (
            "ledger_entries",
            "gross_amount",
            Decimal("-0.01"),
            "ck_ledger_entries_gross_amount_positive",
        ),
        ("settlements", "net_amount", Decimal("0"), "ck_settlements_net_amount_positive"),
        ("settlements", "net_amount", Decimal("-0.01"), "ck_settlements_net_amount_positive"),
        ("settlements", "gross_amount", Decimal("0"), "ck_settlements_gross_amount_positive"),
        ("settlements", "gross_amount", Decimal("-0.01"), "ck_settlements_gross_amount_positive"),
        # RN-02: ^[A-Z]{3}$ in each table
        ("contracts", "currency", "brl", "ck_contracts_currency_iso_4217"),
        ("contracts", "currency", "BR", "ck_contracts_currency_iso_4217"),
        ("ledger_entries", "currency", "Brl", "ck_ledger_entries_currency_iso_4217"),
        ("ledger_entries", "currency", "B1L", "ck_ledger_entries_currency_iso_4217"),
        ("settlements", "currency", "BR ", "ck_settlements_currency_iso_4217"),
        ("settlements", "currency", "ÀBC", "ck_settlements_currency_iso_4217"),
    ],
)
def test_rn02_rn04_rn05_rn17_rn41_check_constraint_rejects_invalid_value(
    connection: Connection, table: str, column: str, value: object, constraint: str
) -> None:
    # Act
    with pytest.raises(IntegrityError) as exc_info:
        _insert(connection, table, **{column: value})
    # Assert
    assert _violated_constraint(exc_info.value) == constraint


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        ("contracts", "fee_rate", Decimal("0")),
        ("contracts", "fee_rate", Decimal("0.999999")),
        ("contracts", "fixed_fee", Decimal("0.00")),
        ("contracts", "amount_tolerance", Decimal("0.00")),
        ("contracts", "settlement_days", 0),
        ("contracts", "date_tolerance_days", 0),
        ("contracts", "valid_until", date(2026, 12, 31)),
        ("ledger_entries", "gross_amount", Decimal("0.01")),
        ("settlements", "net_amount", Decimal("0.01")),
        ("settlements", "gross_amount", Decimal("0.01")),
        ("settlements", "gross_amount", None),
        ("contracts", "currency", "USD"),
        ("ledger_entries", "currency", "XXX"),
        ("settlements", "currency", "EUR"),
    ],
)
def test_rn02_rn04_rn05_rn17_rn41_check_constraint_accepts_limit_value(
    connection: Connection, table: str, column: str, value: object
) -> None:
    # Act
    _insert(connection, table, **{column: value})
    # Assert
    assert _count(connection, table) == 1


@pytest.mark.parametrize("table", ["contracts", "ledger_entries", "settlements"])
def test_rn02_currency_longer_than_three_letters_is_rejected(
    connection: Connection, table: str
) -> None:
    # Act / Assert: VARCHAR(3) refuses it before the CHECK runs; never truncated
    with pytest.raises(DataError, match="too long"):
        _insert(connection, table, currency="BRLL")


def test_rn06_contract_validity_bounds_are_not_checked_by_the_database(
    connection: Connection,
) -> None:
    # Arrange / Act: user decision, no CHECK valid_from <= valid_until in this increment
    _insert(connection, "contracts", valid_from=date(2026, 2, 1), valid_until=date(2026, 1, 1))
    # Assert
    assert _count(connection, "contracts") == 1


# ---------------------------------------------------------------- UNIQUE (RN-21)


def test_rn21_ledger_entry_is_unique_by_source_and_transaction_id(
    connection: Connection,
) -> None:
    # Arrange
    _insert(connection, "ledger_entries")
    # Act
    with pytest.raises(IntegrityError) as exc_info:
        _insert(connection, "ledger_entries", gross_amount=Decimal("200.00"))
    # Assert
    assert _violated_constraint(exc_info.value) == "uq_ledger_entries_source_transaction_id"


def test_rn21_same_transaction_id_in_another_source_is_accepted(connection: Connection) -> None:
    # Act
    _insert(connection, "ledger_entries", source="ACQUIRER_A")
    _insert(connection, "ledger_entries", source="ACQUIRER_B")
    # Assert
    assert _count(connection, "ledger_entries") == 2


def test_rn21_settlement_is_unique_by_source_and_settlement_id(connection: Connection) -> None:
    # Arrange
    _insert(connection, "settlements")
    # Act
    with pytest.raises(IntegrityError) as exc_info:
        _insert(connection, "settlements", transaction_id="TX-2")
    # Assert
    assert _violated_constraint(exc_info.value) == "uq_settlements_source_settlement_id"


def test_rn21_same_settlement_id_in_another_source_is_accepted(connection: Connection) -> None:
    # Act
    _insert(connection, "settlements", source="ACQUIRER_A")
    _insert(connection, "settlements", source="ACQUIRER_B")
    # Assert
    assert _count(connection, "settlements") == 2


def test_rn14_rn21_settlements_sharing_transaction_id_with_distinct_ids_are_stored(
    connection: Connection,
) -> None:
    # Act: a duplicate charge must be storable so that RN-14 can flag it as DUPLICADO
    _insert(connection, "settlements", settlement_id="ST-1")
    _insert(connection, "settlements", settlement_id="ST-2")
    # Assert
    assert _count(connection, "settlements") == 2


# ---------------------------------------------------------------- NUMERIC limits (RN-41)


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("ledger_entries", "gross_amount"),
        ("settlements", "net_amount"),
        ("settlements", "gross_amount"),
        ("contracts", "fixed_fee"),
        ("contracts", "amount_tolerance"),
    ],
)
def test_rn41_amount_above_numeric_18_2_is_rejected_not_truncated(
    connection: Connection, table: str, column: str
) -> None:
    # Act / Assert: 17 integer digits do not fit NUMERIC(18,2) (16 integer digits)
    with pytest.raises(DataError, match="numeric field overflow"):
        _insert(connection, table, **{column: Decimal("10000000000000000.00")})


def test_rn41_largest_numeric_18_2_amount_is_stored_exactly(connection: Connection) -> None:
    # Arrange
    _insert(connection, "ledger_entries", gross_amount=Decimal("9999999999999999.99"))
    # Act
    stored = connection.execute(select(LedgerEntryModel.gross_amount)).scalar_one()
    # Assert
    assert stored == Decimal("9999999999999999.99")


# ---------------------------------------------------------------- Characterization (RN-01)


@pytest.mark.parametrize(
    ("table", "column", "inserted", "stored"),
    [
        # Half away from zero: HALF_EVEN would give 100.00 here.
        ("ledger_entries", "gross_amount", Decimal("100.005"), Decimal("100.01")),
        ("settlements", "net_amount", Decimal("100.005"), Decimal("100.01")),
        # Silent rounding of the scale (same result under HALF_EVEN; shows no rejection).
        ("contracts", "fee_rate", Decimal("0.0199995"), Decimal("0.020000")),
        # Half away from zero: HALF_EVEN would give 0.000000 here.
        ("contracts", "fee_rate", Decimal("0.0000005"), Decimal("0.000001")),
    ],
)
def test_rn01_rn41_database_silently_rounds_extra_decimal_places_on_direct_insert(
    connection: Connection, table: str, column: str, inserted: Decimal, stored: Decimal
) -> None:
    """Characterization: PostgreSQL rounds the scale instead of rejecting it.

    No CHECK can prevent it (typmod coercion happens first). RN-01 is protected only by
    writing through the domain (`Money` <= 2 places, `Contract` fee rate <= 6) and the
    mappers; repositories must never insert raw boundary values.
    """
    # Act: direct insert, bypassing the domain on purpose
    _insert(connection, table, **{column: inserted})
    # Assert
    value = connection.execute(select(_TABLES[table].c[column])).scalar_one()
    assert value == stored


# ---------------------------------------------------------------- identifiers (RN-41)

_IDENTIFIER_COLUMNS = [
    ("contracts", "source"),
    ("ledger_entries", "source"),
    ("ledger_entries", "transaction_id"),
    ("settlements", "source"),
    ("settlements", "transaction_id"),
    ("settlements", "settlement_id"),
    ("batches", "source"),
]


@pytest.mark.parametrize(("table", "column"), _IDENTIFIER_COLUMNS)
@pytest.mark.parametrize(
    "value",
    [pytest.param("T" * 129, id="129-ascii"), pytest.param("\u00e9" * 129, id="129-two-byte")],
)
def test_rn41_identifier_above_128_characters_is_rejected_by_the_database(
    connection: Connection, table: str, column: str, value: str
) -> None:
    # Act: a direct insert, bypassing the boundary validation
    with pytest.raises(IntegrityError) as exc_info:
        _insert(connection, table, **{column: value})
    # Assert: rejected by the named CHECK, never truncated
    assert _violated_constraint(exc_info.value) == f"ck_{table}_{column}_max_length"


@pytest.mark.parametrize(("table", "column"), _IDENTIFIER_COLUMNS)
@pytest.mark.parametrize(
    "value",
    [
        pytest.param("T" * 128, id="128-ascii"),
        pytest.param("\U0001f600" * 128, id="128-astral"),
        pytest.param("T" * 127 + " ", id="128-trailing-space"),
    ],
)
def test_rn41_identifier_of_128_characters_is_stored_unchanged(
    connection: Connection, table: str, column: str, value: str
) -> None:
    # Act
    _insert(connection, table, **{column: value})
    # Assert: characters (code points), not bytes; stored exactly as given
    stored = connection.execute(select(_TABLES[table].c[column])).scalar_one()
    assert stored == value


@pytest.mark.parametrize(("table", "column"), _IDENTIFIER_COLUMNS)
def test_rn41_identifier_with_trailing_spaces_beyond_128_is_rejected_not_truncated(
    connection: Connection, table: str, column: str
) -> None:
    # Act: VARCHAR(128) would silently cut excess spaces; the CHECK rejects them
    with pytest.raises(IntegrityError) as exc_info:
        _insert(connection, table, **{column: "T" * 128 + "   "})
    # Assert
    assert _violated_constraint(exc_info.value) == f"ck_{table}_{column}_max_length"
