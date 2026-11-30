"""Migration ``0004``: the ``idempotency_keys`` table and its constraints on PostgreSQL 17.

Rules: RN-22 (one key per route: ``UNIQUE (route, idempotency_key)``; key of 1 to 128
characters from 0x21 to 0x7E; request hash as lowercase SHA-256 hex; only 200, 201 and 409
stored; response columns all set or all empty; creation instant set by the database).
"""

import psycopg.errors
import pytest
from sqlalchemy import Connection, Table, func, insert, inspect, select
from sqlalchemy.exc import IntegrityError

from conciliacao.infrastructure.db.models import IdempotencyKeyModel

pytestmark = pytest.mark.integration

_KEYS: Table = IdempotencyKeyModel.__table__  # type: ignore[assignment]
_VALID_ROW: dict[str, object] = {
    "route": "POST /batches",
    "idempotency_key": "key-1",
    "request_hash": "0f" * 32,
    "response_status": 201,
    "response_media_type": "application/json",
    "response_body": b"{}",
}


def _insert(connection: Connection, **overrides: object) -> None:
    connection.execute(insert(_KEYS).values({**_VALID_ROW, **overrides}))


def _violated_constraint(error: IntegrityError) -> str | None:
    assert isinstance(error.orig, psycopg.errors.IntegrityError)
    return error.orig.diag.constraint_name


def _count(connection: Connection) -> int:
    return connection.execute(select(func.count()).select_from(_KEYS)).scalar_one()


def test_rn22_upgrade_head_creates_the_named_constraints(connection: Connection) -> None:
    # Act
    inspector = inspect(connection)
    checks = {check["name"] for check in inspector.get_check_constraints("idempotency_keys")}
    uniques = [
        (unique["name"], unique["column_names"])
        for unique in inspector.get_unique_constraints("idempotency_keys")
    ]
    # Assert
    assert checks == {
        "ck_idempotency_keys_route_format",
        "ck_idempotency_keys_idempotency_key_length",
        "ck_idempotency_keys_idempotency_key_format",
        "ck_idempotency_keys_request_hash_sha256_hex",
        "ck_idempotency_keys_response_status_stored",
        "ck_idempotency_keys_response_complete",
    }
    assert uniques == [("uq_idempotency_keys_route_idempotency_key", ["route", "idempotency_key"])]


@pytest.mark.parametrize(
    ("column", "value", "constraint"),
    [
        ("idempotency_key", "k" * 129, "ck_idempotency_keys_idempotency_key_length"),
        ("idempotency_key", "a b", "ck_idempotency_keys_idempotency_key_format"),
        ("idempotency_key", "a\t", "ck_idempotency_keys_idempotency_key_format"),
        ("idempotency_key", "a\x7f", "ck_idempotency_keys_idempotency_key_format"),
        ("idempotency_key", "ação", "ck_idempotency_keys_idempotency_key_format"),
        ("route", "/batches", "ck_idempotency_keys_route_format"),
        ("route", "post /batches", "ck_idempotency_keys_route_format"),
        ("request_hash", "0F" * 32, "ck_idempotency_keys_request_hash_sha256_hex"),
        ("request_hash", "0f" * 31, "ck_idempotency_keys_request_hash_sha256_hex"),
        ("response_status", 422, "ck_idempotency_keys_response_status_stored"),
        ("response_status", 500, "ck_idempotency_keys_response_status_stored"),
        ("response_body", None, "ck_idempotency_keys_response_complete"),
        ("response_media_type", None, "ck_idempotency_keys_response_complete"),
        ("response_status", None, "ck_idempotency_keys_response_complete"),
    ],
)
def test_rn22_check_constraint_rejects_invalid_value(
    connection: Connection, column: str, value: object, constraint: str
) -> None:
    # Act
    with pytest.raises(IntegrityError) as error:
        _insert(connection, **{column: value})
    # Assert
    assert _violated_constraint(error.value) == constraint


def test_rn22_empty_key_is_rejected(connection: Connection) -> None:
    # Act
    with pytest.raises(IntegrityError) as error:
        _insert(connection, idempotency_key="")
    # Assert: it breaks both checks; PostgreSQL reports the first one it evaluates
    assert _violated_constraint(error.value) in {
        "ck_idempotency_keys_idempotency_key_length",
        "ck_idempotency_keys_idempotency_key_format",
    }


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"idempotency_key": "!"}, id="key-0x21"),
        pytest.param({"idempotency_key": "~"}, id="key-0x7e"),
        pytest.param({"idempotency_key": "k" * 128}, id="key-128"),
        pytest.param({"response_status": 200}, id="200"),
        pytest.param({"response_status": 409}, id="409"),
        pytest.param(
            {"response_status": None, "response_media_type": None, "response_body": None},
            id="pending",
        ),
    ],
)
def test_rn22_check_constraints_accept_valid_rows(
    connection: Connection, overrides: dict[str, object]
) -> None:
    # Act
    _insert(connection, **overrides)
    # Assert
    assert _count(connection) == 1


def test_rn22_key_is_unique_by_route(connection: Connection) -> None:
    # Arrange
    _insert(connection)
    _insert(connection, route="POST /contracts")
    # Act
    with pytest.raises(IntegrityError) as error:
        _insert(connection, request_hash="a1" * 32)
    # Assert
    assert _violated_constraint(error.value) == "uq_idempotency_keys_route_idempotency_key"
