"""``POST /contracts`` and ``GET /contracts`` end to end on a real PostgreSQL 17 (RN-04 to
RN-06, RN-16, RN-41).

HTTP -> `create_app` -> `RegisterContract` / `ListContracts` -> `SqlAlchemyUnitOfWork` ->
PostgreSQL. Also the limits of the columns (``INTEGER`` day counts, RN-17;
``NUMERIC(18,2)`` money terms, RN-41): accepted at the limit and read back, rejected with 422
above it, never a 500 from the database. Same Docker policy as `tests/integration` (shared
fixtures in `tests.postgres_fixtures`); the `engine` fixture truncates every table at the end.
"""

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.api.app import create_app

pytestmark = pytest.mark.e2e

BODY: dict[str, Any] = {
    "source": "ACQUIRER_A",
    "currency": "BRL",
    "fee_rate": "0.0199",
    "fixed_fee": "0",
    "settlement_days": 2,
    "date_tolerance_days": 1,
    "valid_from": "2026-01-01",
    "valid_until": None,
}


@pytest.fixture
def client(session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    with TestClient(create_app(session_factory)) as test_client:
        yield test_client


def _rows(engine: Engine) -> list[tuple[object, ...]]:
    """Every stored contract, read straight from the table, as text."""
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT source, currency, fee_rate::text, fixed_fee::text, "
                "amount_tolerance::text, settlement_days, date_tolerance_days, "
                "valid_from::text, valid_until::text FROM contracts ORDER BY id"
            )
        ).all()
    return [tuple(row) for row in rows]


def test_rn04_rn05_post_then_get_answer_the_same_json(client: TestClient, engine: Engine) -> None:
    # Act
    posted = client.post("/contracts", json=BODY)
    listed = client.get("/contracts")
    # Assert: the database returns NUMERIC(9,6) "0.019900"; both answers have 6 places, and the
    # omitted tolerance is explicit as 0.00 (RN-05)
    assert posted.status_code == 201
    assert listed.status_code == 200
    assert posted.json() == {
        "source": "ACQUIRER_A",
        "currency": "BRL",
        "fee_rate": "0.019900",
        "fixed_fee": "0.00",
        "amount_tolerance": "0.00",
        "settlement_days": 2,
        "date_tolerance_days": 1,
        "valid_from": "2026-01-01",
        "valid_until": None,
    }
    assert listed.json() == [posted.json()]
    assert listed.content == f"[{posted.content.decode()}]".encode()  # byte for byte
    assert _rows(engine) == [
        ("ACQUIRER_A", "BRL", "0.019900", "0.00", "0.00", 2, 1, "2026-01-01", None)
    ]


def test_rn06_duplicated_contract_is_accepted_and_listed_in_insertion_order(
    client: TestClient, engine: Engine
) -> None:
    # Arrange
    other = {
        **BODY,
        "source": "ACQUIRER_0",
        "amount_tolerance": "0.05",
        "valid_until": "2026-12-31",
    }
    # Act
    first = client.post("/contracts", json=BODY)
    second = client.post("/contracts", json=other)
    third = client.post("/contracts", json=BODY)
    listed = client.get("/contracts")
    # Assert
    assert [first.status_code, second.status_code, third.status_code] == [201, 201, 201]
    assert listed.json() == [first.json(), second.json(), third.json()]
    assert second.json()["amount_tolerance"] == "0.05"
    assert second.json()["valid_until"] == "2026-12-31"
    assert len(_rows(engine)) == 3


def test_rn41_source_longer_than_128_characters_answers_422_and_stores_nothing(
    client: TestClient, engine: Engine
) -> None:
    # Act
    response = client.post("/contracts", json={**BODY, "source": "A" * 129})
    # Assert
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == (
        "invalid request: body.source: source must not exceed 128 characters"
    )
    assert _rows(engine) == []


MAX_DAYS = 3_650  # business ceiling of settlement_days and date_tolerance_days (RN-41)


def test_rn17_rn41_day_counts_at_the_business_ceiling_are_stored_and_read_back(
    client: TestClient, engine: Engine
) -> None:
    # Arrange
    body = {**BODY, "settlement_days": MAX_DAYS, "date_tolerance_days": MAX_DAYS}
    # Act
    posted = client.post("/contracts", json=body)
    listed = client.get("/contracts")
    # Assert
    assert posted.status_code == 201
    assert listed.json() == [posted.json()]
    assert (posted.json()["settlement_days"], posted.json()["date_tolerance_days"]) == (
        MAX_DAYS,
        MAX_DAYS,
    )
    assert [row[5:7] for row in _rows(engine)] == [(MAX_DAYS, MAX_DAYS)]


@pytest.mark.parametrize("field", ["settlement_days", "date_tolerance_days"])
@pytest.mark.parametrize("value", [MAX_DAYS + 1, 2_147_483_648])
def test_rn17_rn41_day_count_above_the_business_ceiling_answers_422_never_500(
    client: TestClient, engine: Engine, field: str, value: int
) -> None:
    # Act
    response = client.post("/contracts", json={**BODY, field: value})
    # Assert: rejected at the edge, before the database, without echoing the value
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert str(value) not in response.text
    assert _rows(engine) == []


def test_rn41_largest_money_terms_of_numeric_18_2_are_stored_and_read_back(
    client: TestClient, engine: Engine
) -> None:
    # Arrange: 16 integer digits, the most NUMERIC(18,2) holds
    largest = "9999999999999999.99"
    body = {**BODY, "fixed_fee": largest, "amount_tolerance": largest}
    # Act
    posted = client.post("/contracts", json=body)
    listed = client.get("/contracts")
    # Assert
    assert posted.status_code == 201
    assert (posted.json()["fixed_fee"], posted.json()["amount_tolerance"]) == (largest, largest)
    assert listed.json() == [posted.json()]
    assert [row[3:5] for row in _rows(engine)] == [(largest, largest)]


def test_rn41_lone_surrogate_in_source_answers_422_never_500(
    client: TestClient, engine: Engine
) -> None:
    # Arrange: valid JSON escape of a lone surrogate, which PostgreSQL could not encode
    raw = json.dumps({**BODY, "source": "A" + chr(0xD800)}).encode()
    # Act
    response = client.post("/contracts", content=raw, headers={"Content-Type": "application/json"})
    # Assert
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert _rows(engine) == []
