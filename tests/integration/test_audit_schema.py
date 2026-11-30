"""Migration ``0005`` on PostgreSQL 17: results and audit trail, append-only (RN-30 to RN-34).

- Named constraints of ``reconciliation_results`` (status, discrepancies in the fixed order,
  identifier limits, linear history per key) and of ``audit_events`` (types, states, reason
  required for manual events, non-blank reason and author, hashes as 64 lowercase hex).
- RN-32: a trigger refuses ``UPDATE``, ``DELETE`` and ``TRUNCATE`` on both tables, proved
  here with direct SQL (no repository involved).
- Test cleanup (decision of increment 7a): ``SET LOCAL session_replication_role = replica``
  inside the cleanup transaction skips the trigger, ``TRUNCATE`` included, without
  disabling it; the next transaction is protected again.

Every test runs in a transaction that is rolled back (`connection` fixture), except the
cleanup one, which uses the real cleanup function on committed data.
"""

from collections.abc import Callable
from datetime import UTC, date, datetime
from uuid import UUID

import psycopg.errors
import pytest
from sqlalchemy import Connection, Engine, Table, func, insert, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from conciliacao.infrastructure.db.models import AuditEventModel, ReconciliationResultModel
from tests.postgres_fixtures import truncate_all_tables

pytestmark = pytest.mark.integration

_RESULTS: Table = ReconciliationResultModel.__table__  # type: ignore[assignment]
_EVENTS: Table = AuditEventModel.__table__  # type: ignore[assignment]

_RESULT_ROW: dict[str, object] = {
    "result_id": UUID(int=1, version=4),
    "source": "ACQUIRER_A",
    "transaction_id": "TX-1",
    "status": "DIVERGENTE",
    "discrepancies": "VALOR,PRAZO",
    "reference_date": date(2026, 3, 20),
    "previous_result_id": None,
}
_EVENT_ROW: dict[str, object] = {
    "event_id": UUID(int=11, version=4),
    "event_type": "TRANSICAO_AUTOMATICA",
    "entity_type": "RESULTADO_CONCILIACAO",
    "entity_id": UUID(int=1, version=4),
    "previous_state": None,
    "new_state": "CONCILIADO",
    "reason": None,
    "author": "sistema",
    "occurred_at": datetime(2026, 11, 30, 12, 34, 56, 123456, tzinfo=UTC),
    "correlation_id": UUID(int=99, version=4),
    "previous_hash": "0" * 64,
    "hash": "ab" * 32,
}


_TABLES = {"reconciliation_results": _RESULTS, "audit_events": _EVENTS}


def _insert_result(connection: Connection, **overrides: object) -> None:
    connection.execute(insert(_RESULTS).values({**_RESULT_ROW, **overrides}))


def _insert_event(connection: Connection, **overrides: object) -> None:
    connection.execute(insert(_EVENTS).values({**_EVENT_ROW, **overrides}))


def _violated_constraint(error: IntegrityError) -> str | None:
    assert isinstance(error.orig, psycopg.errors.IntegrityError)
    return error.orig.diag.constraint_name


def _count(connection: Connection, table: Table) -> int:
    return connection.execute(select(func.count()).select_from(table)).scalar_one()


# ---------------------------------------------------------------- schema


def test_rn30_rn33_upgrade_head_creates_the_named_constraints(connection: Connection) -> None:
    # Act
    inspector = inspect(connection)
    result_checks = {c["name"] for c in inspector.get_check_constraints("reconciliation_results")}
    event_checks = {c["name"] for c in inspector.get_check_constraints("audit_events")}
    result_uniques = {
        (u["name"], tuple(u["column_names"]))
        for u in inspector.get_unique_constraints("reconciliation_results")
    }
    event_uniques = {
        (u["name"], tuple(u["column_names"]))
        for u in inspector.get_unique_constraints("audit_events")
    }
    foreign_keys = [
        (fk["name"], fk["constrained_columns"], fk["referred_columns"], fk["options"])
        for fk in inspector.get_foreign_keys("reconciliation_results")
    ]
    # Assert
    assert result_checks == {
        "ck_reconciliation_results_status_valid",
        "ck_reconciliation_results_discrepancies_canonical",
        "ck_reconciliation_results_not_own_previous",
        "ck_reconciliation_results_source_max_length",
        "ck_reconciliation_results_transaction_id_max_length",
    }
    assert event_checks == {
        "ck_audit_events_event_type_valid",
        "ck_audit_events_entity_type_valid",
        "ck_audit_events_previous_state_valid",
        "ck_audit_events_new_state_valid",
        "ck_audit_events_reason_not_blank",
        "ck_audit_events_reason_required_for_manual",
        "ck_audit_events_author_not_blank",
        "ck_audit_events_previous_hash_sha256_hex",
        "ck_audit_events_hash_sha256_hex",
    }
    assert result_uniques == {
        ("uq_reconciliation_results_result_id", ("result_id",)),
        ("uq_reconciliation_results_previous_result_id", ("previous_result_id",)),
        (
            "uq_reconciliation_results_source_transaction_id_result_id",
            ("source", "transaction_id", "result_id"),
        ),
    }
    assert event_uniques == {
        ("uq_audit_events_event_id", ("event_id",)),
        ("uq_audit_events_hash", ("hash",)),
        ("uq_audit_events_previous_hash", ("previous_hash",)),
    }
    # RN-34: same key enforced by the composite key; no ON DELETE CASCADE
    assert foreign_keys == [
        (
            "fk_reconciliation_results_previous_result",
            ["source", "transaction_id", "previous_result_id"],
            ["source", "transaction_id", "result_id"],
            {},
        )
    ]


@pytest.mark.parametrize("table", ["reconciliation_results", "audit_events"])
def test_rn32_upgrade_head_creates_the_append_only_trigger(
    connection: Connection, table: str
) -> None:
    # Act
    rows = connection.execute(
        text(
            "SELECT pg_get_triggerdef(oid), tgenabled FROM pg_trigger "
            "WHERE tgrelid = CAST(:table AS regclass) AND NOT tgisinternal"
        ),
        {"table": table},
    ).all()
    # Assert: the only user trigger, statement level, enabled ("O" = fires in origin mode);
    # PostgreSQL writes the events in its own order (DELETE before UPDATE)
    assert [tuple(row) for row in rows] == [
        (
            f"CREATE TRIGGER {table}_append_only BEFORE DELETE OR UPDATE OR TRUNCATE "
            f"ON public.{table} FOR EACH STATEMENT EXECUTE FUNCTION forbid_append_only_change()",
            "O",
        )
    ]


# ---------------------------------------------------------------- RN-32: direct SQL refused


_UPDATE_OR_DELETE = [
    pytest.param(
        "reconciliation_results", "UPDATE {} SET status = 'CONCILIADO'", id="results-update"
    ),
    pytest.param("reconciliation_results", "DELETE FROM {}", id="results-delete"),
    pytest.param("audit_events", "UPDATE {} SET reason = 'adulterado'", id="events-update"),
    pytest.param("audit_events", "DELETE FROM {}", id="events-delete"),
]


@pytest.mark.parametrize(("table", "statement"), _UPDATE_OR_DELETE)
def test_rn32_rn34_update_and_delete_are_refused_by_the_database(
    connection: Connection, table: str, statement: str
) -> None:
    # Arrange
    _insert_result(connection)
    _insert_event(connection)
    # Act / Assert
    with pytest.raises(DBAPIError, match=f"on table {table} is not allowed: append-only"):
        connection.execute(text(statement.format(table)))


@pytest.mark.parametrize(("table", "statement"), _UPDATE_OR_DELETE)
def test_rn32_update_and_delete_are_refused_even_without_matching_rows(
    connection: Connection, table: str, statement: str
) -> None:
    # Act / Assert: a statement-level trigger: the statement itself is refused
    with pytest.raises(DBAPIError, match="append-only"):
        connection.execute(text(statement.format(table) + " WHERE false"))


@pytest.mark.parametrize("table", ["reconciliation_results", "audit_events"])
def test_rn32_rn34_truncate_is_refused_by_the_database(connection: Connection, table: str) -> None:
    # Arrange
    _insert_result(connection)
    _insert_event(connection)
    # Act / Assert
    with pytest.raises(DBAPIError, match=f"TRUNCATE on table {table} is not allowed"):
        connection.execute(text(f"TRUNCATE {table}"))


def test_rn32_refused_update_leaves_the_row_unchanged(engine: Engine) -> None:
    # Arrange: committed, so the check reads it from another transaction
    with engine.begin() as conn:
        _insert_event(conn)
    # Act
    with pytest.raises(DBAPIError, match="append-only"), engine.begin() as conn:
        conn.execute(text("UPDATE audit_events SET reason = 'adulterado'"))
    # Assert
    with engine.connect() as conn:
        assert conn.execute(select(_EVENTS.c.reason)).scalar_one() is None


# ---------------------------------------------------------------- test cleanup strategy


@pytest.mark.parametrize("table", ["reconciliation_results", "audit_events"])
def test_rn32_replica_role_skips_the_trigger_truncate_included(
    connection: Connection, table: str
) -> None:
    # Arrange
    _insert_result(connection)
    _insert_event(connection)
    # Act: what the test cleanup does, limited to its transaction by SET LOCAL
    connection.execute(text("SET LOCAL session_replication_role = replica"))
    connection.execute(text(f"TRUNCATE {table}"))
    # Assert
    assert _count(connection, _TABLES[table]) == 0


def test_rn32_test_cleanup_empties_the_tables_and_keeps_the_protection(engine: Engine) -> None:
    # Arrange
    with engine.begin() as conn:
        _insert_result(conn)
        _insert_event(conn)
    # Act
    truncate_all_tables(engine)
    # Assert: empty, the trigger still enabled and still refusing in a new transaction
    with engine.connect() as conn:
        assert (_count(conn, _RESULTS), _count(conn, _EVENTS)) == (0, 0)
        assert conn.execute(text("SHOW session_replication_role")).scalar_one() == "origin"
    with pytest.raises(DBAPIError, match="append-only"), engine.begin() as conn:
        conn.execute(text("TRUNCATE audit_events"))


# ---------------------------------------------------------------- reconciliation_results


@pytest.mark.parametrize(
    ("column", "value", "constraint"),
    [
        ("status", "conciliado", "ck_reconciliation_results_status_valid"),
        ("status", "FINALIZADO", "ck_reconciliation_results_status_valid"),
        ("discrepancies", "PRAZO,VALOR", "ck_reconciliation_results_discrepancies_canonical"),
        ("discrepancies", "VALOR,VALOR", "ck_reconciliation_results_discrepancies_canonical"),
        ("discrepancies", "VALOR,", "ck_reconciliation_results_discrepancies_canonical"),
        ("discrepancies", ",VALOR", "ck_reconciliation_results_discrepancies_canonical"),
        ("discrepancies", "VALOR, PRAZO", "ck_reconciliation_results_discrepancies_canonical"),
        ("discrepancies", "valor", "ck_reconciliation_results_discrepancies_canonical"),
        ("discrepancies", "OUTRA", "ck_reconciliation_results_discrepancies_canonical"),
        ("discrepancies", ",", "ck_reconciliation_results_discrepancies_canonical"),
        ("source", "s" * 129, "ck_reconciliation_results_source_max_length"),
        ("transaction_id", "t" * 129, "ck_reconciliation_results_transaction_id_max_length"),
        (
            "previous_result_id",
            UUID(int=1, version=4),
            "ck_reconciliation_results_not_own_previous",
        ),
    ],
)
def test_rn12_rn30_rn41_result_check_rejects_invalid_value(
    connection: Connection, column: str, value: object, constraint: str
) -> None:
    # Act
    with pytest.raises(IntegrityError) as error:
        _insert_result(connection, **{column: value})
    # Assert
    assert _violated_constraint(error.value) == constraint


@pytest.mark.parametrize(
    "discrepancies",
    ["", "DUPLICIDADE", "VALOR,PRAZO,MOEDA,ORFAO_INTERNO,ORFAO_EXTERNO,DUPLICIDADE", "PRAZO,MOEDA"],
)
def test_rn12_result_check_accepts_discrepancies_in_the_fixed_order(
    connection: Connection, discrepancies: str
) -> None:
    # Act
    _insert_result(connection, discrepancies=discrepancies)
    # Assert
    assert _count(connection, _RESULTS) == 1


def _second(connection: Connection, **overrides: object) -> None:
    _insert_result(
        connection,
        **{"result_id": UUID(int=2, version=4), "previous_result_id": UUID(int=1, version=4)}
        | overrides,
    )


def _second_then_a_fork(connection: Connection) -> None:
    _second(connection)
    _second(connection, result_id=UUID(int=3, version=4))


@pytest.mark.parametrize(
    ("write", "constraint"),
    [
        pytest.param(
            lambda c: _insert_result(c, result_id=UUID(int=2, version=4)),
            "uq_reconciliation_results_first_result_per_key",
            id="second-first-of-the-key",
        ),
        pytest.param(
            _second_then_a_fork,
            "uq_reconciliation_results_previous_result_id",
            id="fork",
        ),
        pytest.param(
            lambda c: _second(c, previous_result_id=UUID(int=8, version=4)),
            "fk_reconciliation_results_previous_result",
            id="unknown-previous",
        ),
        pytest.param(
            lambda c: _second(c, transaction_id="TX-2"),
            "fk_reconciliation_results_previous_result",
            id="previous-of-another-key",
        ),
        pytest.param(
            lambda c: _insert_result(c, source="ACQUIRER_B"),
            None,
            id="same-result-id-other-key",
        ),
    ],
)
def test_rn30_history_of_a_key_is_linear_in_the_database(
    connection: Connection, write: Callable[[Connection], object], constraint: str | None
) -> None:
    # Arrange
    _insert_result(connection)
    # Act
    with pytest.raises(IntegrityError) as error:
        write(connection)
    # Assert: `None` stands for the unique result_id
    assert _violated_constraint(error.value) == (
        constraint or "uq_reconciliation_results_result_id"
    )


def test_rn30_next_result_of_the_same_key_is_accepted(connection: Connection) -> None:
    # Arrange
    _insert_result(connection)
    # Act
    _second(connection)
    _insert_result(connection, result_id=UUID(int=3, version=4), source="ACQUIRER_B")
    # Assert
    assert _count(connection, _RESULTS) == 3


# ---------------------------------------------------------------- audit_events


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"event_type": "AJUSTE_MANUAL"}, "ck_audit_events_event_type_valid"),
        ({"entity_type": "LOTE"}, "ck_audit_events_entity_type_valid"),
        ({"previous_state": "pendente"}, "ck_audit_events_previous_state_valid"),
        ({"new_state": "OUTRO"}, "ck_audit_events_new_state_valid"),
        ({"reason": ""}, "ck_audit_events_reason_not_blank"),
        ({"reason": " \t\n"}, "ck_audit_events_reason_not_blank"),
        ({"event_type": "AJUSTE"}, "ck_audit_events_reason_required_for_manual"),
        ({"event_type": "RESOLUCAO"}, "ck_audit_events_reason_required_for_manual"),
        ({"event_type": "ESTORNO"}, "ck_audit_events_reason_required_for_manual"),
        ({"author": ""}, "ck_audit_events_author_not_blank"),
        ({"author": "   "}, "ck_audit_events_author_not_blank"),
        ({"previous_hash": "0" * 63}, "ck_audit_events_previous_hash_sha256_hex"),
        ({"previous_hash": "A" * 64}, "ck_audit_events_previous_hash_sha256_hex"),
        ({"hash": "ab" * 31 + "a"}, "ck_audit_events_hash_sha256_hex"),
        ({"hash": "AB" * 32}, "ck_audit_events_hash_sha256_hex"),
        ({"hash": "zz" * 32}, "ck_audit_events_hash_sha256_hex"),
    ],
)
def test_rn31_rn33_event_check_rejects_invalid_value(
    connection: Connection, overrides: dict[str, object], constraint: str
) -> None:
    # Act
    with pytest.raises(IntegrityError) as error:
        _insert_event(connection, **overrides)
    # Assert
    assert _violated_constraint(error.value) == constraint


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"event_type": "AJUSTE", "reason": "motivo"}, id="manual-with-reason"),
        pytest.param({"reason": "motivo opcional"}, id="automatic-with-reason"),
        pytest.param({"previous_state": "PENDENTE"}, id="previous-state"),
    ],
)
def test_rn31_event_check_accepts_valid_rows(
    connection: Connection, overrides: dict[str, object]
) -> None:
    # Act
    _insert_event(connection, **overrides)
    # Assert
    assert _count(connection, _EVENTS) == 1


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"event_id": UUID(int=11, version=4)}, "uq_audit_events_event_id"),
        ({"hash": "ab" * 32}, "uq_audit_events_hash"),
        ({"previous_hash": "0" * 64}, "uq_audit_events_previous_hash"),
    ],
)
def test_rn33_chain_cannot_fork_nor_repeat_in_the_database(
    connection: Connection, overrides: dict[str, object], constraint: str
) -> None:
    # Arrange: a second event that differs from the first only where it must
    _insert_event(connection)
    second = {"event_id": UUID(int=12, version=4), "previous_hash": "ab" * 32, "hash": "cd" * 32}
    # Act
    with pytest.raises(IntegrityError) as error:
        _insert_event(connection, **(second | overrides))
    # Assert
    assert _violated_constraint(error.value) == constraint


def test_rn33_rn40_instant_is_stored_in_utc_with_microseconds(connection: Connection) -> None:
    # Arrange
    _insert_event(connection)
    # Act
    stored = connection.execute(
        text(
            "SELECT to_char(occurred_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.US') "
            "FROM audit_events"
        )
    ).scalar_one()
    # Assert
    assert stored == "2026-11-30 12:34:56.123456"
