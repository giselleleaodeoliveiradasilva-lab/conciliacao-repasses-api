"""Alembic migrations in offline (``--sql``) mode: no database or Docker needed.

Renders the DDL of the hand-written migration and checks the named constraints, plus the
`env.py` behavior (URL from `DATABASE_URL`) and the refused downgrade.

Rules: RN-02, RN-04, RN-05, RN-17, RN-20 to RN-22, RN-30 to RN-34, RN-41.
"""

from io import StringIO
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import CheckConstraint

from conciliacao.infrastructure.db.models import Base

_ALEMBIC_INI = Path(__file__).resolve().parents[4] / "alembic.ini"
_DUMMY_URL = "postgresql+psycopg://user:secret@localhost:5432/conciliacao"


def _config(buffer: StringIO) -> Config:
    return Config(str(_ALEMBIC_INI), output_buffer=buffer)


@pytest.fixture
def upgrade_sql(monkeypatch: pytest.MonkeyPatch) -> str:
    """DDL rendered by ``alembic upgrade head --sql``."""
    monkeypatch.setenv("DATABASE_URL", _DUMMY_URL)
    buffer = StringIO()
    command.upgrade(_config(buffer), "head", sql=True)
    return buffer.getvalue()


@pytest.mark.parametrize(
    "fragment",
    [
        # RN-21
        "CONSTRAINT uq_ledger_entries_source_transaction_id UNIQUE (source, transaction_id)",
        "CONSTRAINT uq_settlements_source_settlement_id UNIQUE (source, settlement_id)",
        # RN-41
        "CONSTRAINT ck_ledger_entries_gross_amount_positive CHECK (gross_amount > 0)",
        "CONSTRAINT ck_settlements_net_amount_positive CHECK (net_amount > 0)",
        "CONSTRAINT ck_settlements_gross_amount_positive "
        "CHECK (gross_amount IS NULL OR gross_amount > 0)",
        # RN-04 / RN-05
        "CONSTRAINT ck_contracts_fee_rate_range CHECK (fee_rate >= 0 AND fee_rate < 1)",
        "CONSTRAINT ck_contracts_fixed_fee_non_negative CHECK (fixed_fee >= 0)",
        "CONSTRAINT ck_contracts_amount_tolerance_non_negative CHECK (amount_tolerance >= 0)",
        # RN-17
        "CONSTRAINT ck_contracts_settlement_days_non_negative CHECK (settlement_days >= 0)",
        "CONSTRAINT ck_contracts_date_tolerance_days_non_negative CHECK (date_tolerance_days >= 0)",
        # RN-02
        "CONSTRAINT ck_contracts_currency_iso_4217 CHECK (currency ~ '^[A-Z]{3}$')",
        "CONSTRAINT ck_ledger_entries_currency_iso_4217 CHECK (currency ~ '^[A-Z]{3}$')",
        "CONSTRAINT ck_settlements_currency_iso_4217 CHECK (currency ~ '^[A-Z]{3}$')",
        # RN-20
        "CONSTRAINT uq_batches_content_hash UNIQUE (content_hash)",
        "CONSTRAINT ck_batches_content_hash_sha256_hex CHECK (content_hash ~ '^[0-9a-f]{64}$')",
        "CONSTRAINT ck_batches_batch_type_valid "
        "CHECK (batch_type IN ('SETTLEMENTS', 'LEDGER_ENTRIES'))",
        # RN-41: identifiers up to 128 characters (revision 0003)
        "CONSTRAINT ck_contracts_source_max_length CHECK (char_length(source) <= 128)",
        "CONSTRAINT ck_ledger_entries_source_max_length CHECK (char_length(source) <= 128)",
        "CONSTRAINT ck_ledger_entries_transaction_id_max_length "
        "CHECK (char_length(transaction_id) <= 128)",
        "CONSTRAINT ck_settlements_source_max_length CHECK (char_length(source) <= 128)",
        "CONSTRAINT ck_settlements_transaction_id_max_length "
        "CHECK (char_length(transaction_id) <= 128)",
        "CONSTRAINT ck_settlements_settlement_id_max_length "
        "CHECK (char_length(settlement_id) <= 128)",
        "CONSTRAINT ck_batches_source_max_length CHECK (char_length(source) <= 128)",
        # Surrogate keys
        "CONSTRAINT pk_batches PRIMARY KEY (id)",
        "CONSTRAINT pk_contracts PRIMARY KEY (id)",
        "CONSTRAINT pk_ledger_entries PRIMARY KEY (id)",
        "CONSTRAINT pk_settlements PRIMARY KEY (id)",
    ],
)
def test_rn02_rn04_rn05_rn17_rn20_rn21_rn41_upgrade_declares_named_constraint(
    upgrade_sql: str, fragment: str
) -> None:
    # Assert
    assert fragment in upgrade_sql


@pytest.mark.parametrize(
    "fragment",
    [
        "fee_rate NUMERIC(9, 6) NOT NULL",
        "fixed_fee NUMERIC(18, 2) NOT NULL",
        "amount_tolerance NUMERIC(18, 2) NOT NULL",
        "gross_amount NUMERIC(18, 2) NOT NULL",  # ledger_entries
        "net_amount NUMERIC(18, 2) NOT NULL",
        "gross_amount NUMERIC(18, 2),",  # settlements: optional (RN-05)
        "valid_until DATE,",  # RN-06: open-ended validity
    ],
)
def test_rn41_upgrade_uses_fixed_numeric_storage(upgrade_sql: str, fragment: str) -> None:
    # Assert
    assert fragment in upgrade_sql


@pytest.mark.parametrize("table", ["contracts", "ledger_entries", "settlements", "batches"])
def test_rn02_rn04_rn05_rn17_rn20_rn41_model_checks_match_the_migration(
    upgrade_sql: str, table: str
) -> None:
    # Arrange: autogenerate does not compare CHECK expressions, so compare them here
    expected = {
        f"CONSTRAINT {constraint.name} CHECK ({constraint.sqltext})"
        for constraint in Base.metadata.tables[table].constraints
        if isinstance(constraint, CheckConstraint)
    }
    # Act
    missing = {fragment for fragment in expected if fragment not in upgrade_sql}
    # Assert
    assert missing == set()


def test_rn34_upgrade_creates_no_cascading_delete(upgrade_sql: str) -> None:
    # Assert
    assert "CASCADE" not in upgrade_sql.upper()


def test_rn34_downgrade_refuses_to_drop_financial_data(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", _DUMMY_URL)
    # Act / Assert
    with pytest.raises(RuntimeError, match="would destroy financial records"):
        command.downgrade(_config(StringIO()), "0001:base", sql=True)


def test_rn20_upgrade_creates_the_batches_table_with_required_columns(upgrade_sql: str) -> None:
    # Assert
    assert "CREATE TABLE batches (" in upgrade_sql
    assert "source VARCHAR NOT NULL" in upgrade_sql
    assert "batch_type VARCHAR NOT NULL" in upgrade_sql
    assert "content_hash VARCHAR(64) NOT NULL" in upgrade_sql


def test_rn34_downgrade_of_0002_refuses_to_drop_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", _DUMMY_URL)
    # Act / Assert
    with pytest.raises(RuntimeError, match=r"would destroy financial records \(batches\)"):
        command.downgrade(_config(StringIO()), "0002:0001", sql=True)


def test_rn34_downgrade_of_0003_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", _DUMMY_URL)
    # Act / Assert
    with pytest.raises(RuntimeError, match="Downgrade of revision 0003 is not supported"):
        command.downgrade(_config(StringIO()), "0003:0002", sql=True)


def test_rn41_identifier_columns_keep_their_type_and_are_not_truncated(upgrade_sql: str) -> None:
    # Assert: the limit is a CHECK; VARCHAR(128) would silently cut excess trailing spaces
    assert "VARCHAR(128)" not in upgrade_sql
    assert "ALTER COLUMN" not in upgrade_sql


def test_env_requires_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.delenv("DATABASE_URL", raising=False)
    # Act / Assert
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        command.upgrade(_config(StringIO()), "head", sql=True)


# ---------------------------------------------------------------- 0004 (RN-22)


@pytest.mark.parametrize(
    "fragment",
    [
        "CREATE TABLE idempotency_keys (",
        "route VARCHAR NOT NULL",
        "idempotency_key VARCHAR NOT NULL",
        "request_hash VARCHAR(64) NOT NULL",
        "response_status INTEGER,",
        "response_media_type VARCHAR,",
        "response_body BYTEA,",
        "created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL",
        "CONSTRAINT pk_idempotency_keys PRIMARY KEY (id)",
        "CONSTRAINT uq_idempotency_keys_route_idempotency_key UNIQUE (route, idempotency_key)",
    ],
)
def test_rn22_upgrade_creates_the_idempotency_keys_table(upgrade_sql: str, fragment: str) -> None:
    # Assert
    assert fragment in upgrade_sql


def test_rn22_model_checks_of_idempotency_keys_match_the_migration(upgrade_sql: str) -> None:
    # Arrange
    expected = {
        f"CONSTRAINT {constraint.name} CHECK ({constraint.sqltext})"
        for constraint in Base.metadata.tables["idempotency_keys"].constraints
        if isinstance(constraint, CheckConstraint)
    }
    # Act
    missing = {fragment for fragment in expected if fragment not in upgrade_sql}
    # Assert
    assert len(expected) == 6
    assert missing == set()


def test_rn22_downgrade_of_0004_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", _DUMMY_URL)
    # Act / Assert
    with pytest.raises(RuntimeError, match="Downgrade of revision 0004 is not supported"):
        command.downgrade(_config(StringIO()), "0004:0003", sql=True)


# ---------------------------------------------------------------- 0005 (RN-30 to RN-34)


@pytest.mark.parametrize(
    "fragment",
    [
        "CREATE TABLE reconciliation_results (",
        "result_id UUID NOT NULL",
        "status VARCHAR NOT NULL",
        "discrepancies VARCHAR NOT NULL",
        "reference_date DATE NOT NULL",
        "previous_result_id UUID,",
        "CONSTRAINT pk_reconciliation_results PRIMARY KEY (id)",
        "CONSTRAINT uq_reconciliation_results_result_id UNIQUE (result_id)",
        "CONSTRAINT uq_reconciliation_results_previous_result_id UNIQUE (previous_result_id)",
        "CONSTRAINT uq_reconciliation_results_source_transaction_id_result_id "
        "UNIQUE (source, transaction_id, result_id)",
        "CONSTRAINT fk_reconciliation_results_previous_result "
        "FOREIGN KEY(source, transaction_id, previous_result_id) "
        "REFERENCES reconciliation_results (source, transaction_id, result_id)",
        "CREATE UNIQUE INDEX uq_reconciliation_results_first_result_per_key "
        "ON reconciliation_results (source, transaction_id) WHERE previous_result_id IS NULL",
        "CREATE TABLE audit_events (",
        "event_id UUID NOT NULL",
        "previous_state VARCHAR,",
        "reason VARCHAR,",
        "occurred_at TIMESTAMP WITH TIME ZONE NOT NULL",
        "correlation_id UUID NOT NULL",
        "previous_hash VARCHAR(64) NOT NULL",
        "hash VARCHAR(64) NOT NULL",
        "CONSTRAINT pk_audit_events PRIMARY KEY (id)",
        "CONSTRAINT uq_audit_events_event_id UNIQUE (event_id)",
        "CONSTRAINT uq_audit_events_hash UNIQUE (hash)",
        "CONSTRAINT uq_audit_events_previous_hash UNIQUE (previous_hash)",
        # RN-32: one statement-level trigger per table refuses UPDATE, DELETE and TRUNCATE
        "CREATE FUNCTION forbid_append_only_change() RETURNS trigger",
        "CREATE TRIGGER reconciliation_results_append_only "
        "BEFORE UPDATE OR DELETE OR TRUNCATE ON reconciliation_results "
        "FOR EACH STATEMENT EXECUTE FUNCTION forbid_append_only_change()",
        "CREATE TRIGGER audit_events_append_only "
        "BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_events "
        "FOR EACH STATEMENT EXECUTE FUNCTION forbid_append_only_change()",
    ],
)
def test_rn30_rn32_rn33_upgrade_creates_results_and_audit_tables(
    upgrade_sql: str, fragment: str
) -> None:
    # Assert
    assert fragment in upgrade_sql


@pytest.mark.parametrize(("table", "count"), [("reconciliation_results", 5), ("audit_events", 9)])
def test_rn30_rn31_rn33_model_checks_of_0005_match_the_migration(
    upgrade_sql: str, table: str, count: int
) -> None:
    # Arrange
    expected = {
        f"CONSTRAINT {constraint.name} CHECK ({constraint.sqltext})"
        for constraint in Base.metadata.tables[table].constraints
        if isinstance(constraint, CheckConstraint)
    }
    # Act
    missing = {fragment for fragment in expected if fragment not in upgrade_sql}
    # Assert
    assert len(expected) == count
    assert missing == set()


def test_rn32_rn34_downgrade_of_0005_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", _DUMMY_URL)
    # Act / Assert
    with pytest.raises(RuntimeError, match="Downgrade of revision 0005 is not supported"):
        command.downgrade(_config(StringIO()), "0005:0004", sql=True)
