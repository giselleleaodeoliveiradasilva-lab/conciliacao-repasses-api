"""``Idempotency-Key`` end to end: the real app on a real PostgreSQL 17 (RN-21, RN-22).

HTTP -> `create_app` -> `RunIdempotently` -> `SqlAlchemyUnitOfWork` -> PostgreSQL. These
tests commit for real; the `engine` fixture truncates every table at the end.
"""

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.api.app import create_app

pytestmark = pytest.mark.e2e

KEY = "e2e-key-1"
CSV = {"Content-Type": "text/csv", "Idempotency-Key": KEY}
LEDGER_QUERY = {"source": "ACQUIRER_A", "batch_type": "ledger_entries"}
LEDGER_HEADER = "transaction_id,transaction_date,gross_amount,currency"
LEDGER_CSV = f"{LEDGER_HEADER}\nTX-1,2026-03-10,100.00,BRL\n"
CONTRACT = json.dumps(
    {
        "source": "ACQUIRER_A",
        "currency": "BRL",
        "fee_rate": "0.0199",
        "fixed_fee": "0.50",
        "settlement_days": 2,
        "date_tolerance_days": 1,
        "valid_from": "2026-01-01",
        "valid_until": None,
    }
).encode("utf-8")


@pytest.fixture
def client(session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    with TestClient(create_app(session_factory)) as test_client:
        yield test_client


def _count(engine: Engine, table: str) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())  # noqa: S608


def _keys(engine: Engine) -> list[tuple[object, ...]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT route, idempotency_key, response_status FROM idempotency_keys ORDER BY id")
        ).all()
    return [tuple(row) for row in rows]


def test_rn22_batch_replay_answers_the_stored_201_and_writes_once(
    client: TestClient, engine: Engine
) -> None:
    # Act
    first = client.post("/batches", params=LEDGER_QUERY, content=LEDGER_CSV, headers=CSV)
    second = client.post("/batches", params=LEDGER_QUERY, content=LEDGER_CSV, headers=CSV)
    # Assert
    assert (first.status_code, second.status_code) == (201, 201)
    assert second.content == first.content
    assert _count(engine, "batches") == 1
    assert _count(engine, "ledger_entries") == 1
    assert _keys(engine) == [("POST /batches", KEY, 201)]


def test_rn21_rn22_conflicting_batch_409_is_stored_with_nothing_written(
    client: TestClient, engine: Engine
) -> None:
    # Arrange
    client.post(
        "/batches", params=LEDGER_QUERY, content=LEDGER_CSV, headers={"Content-Type": "text/csv"}
    )
    conflicting = f"{LEDGER_HEADER}\nTX-0,2026-03-10,1.00,BRL\nTX-1,2026-03-10,200.00,BRL\n"
    # Act
    first = client.post("/batches", params=LEDGER_QUERY, content=conflicting, headers=CSV)
    replay = client.post("/batches", params=LEDGER_QUERY, content=conflicting, headers=CSV)
    # Assert
    assert (first.status_code, replay.status_code) == (409, 409)
    assert replay.content == first.content
    assert _count(engine, "batches") == 1
    assert _count(engine, "ledger_entries") == 1
    assert _keys(engine) == [("POST /batches", KEY, 409)]


def test_rn22_contract_replay_stores_one_contract_and_reuse_answers_409(
    client: TestClient, engine: Engine
) -> None:
    # Arrange
    headers = {"Content-Type": "application/json", "Idempotency-Key": KEY}
    # Act
    first = client.post("/contracts", content=CONTRACT, headers=headers)
    replay = client.post("/contracts", content=CONTRACT, headers=headers)
    reused = client.post("/contracts", content=CONTRACT + b" ", headers=headers)
    # Assert
    assert (first.status_code, replay.status_code, reused.status_code) == (201, 201, 409)
    assert replay.content == first.content
    assert reused.headers["content-type"] == "application/problem+json"
    assert _count(engine, "contracts") == 1
    assert _keys(engine) == [("POST /contracts", KEY, 201)]
