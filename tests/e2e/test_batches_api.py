"""``POST /batches`` end to end: the real app on a real PostgreSQL 17 (RN-20, RN-21, RN-41).

HTTP -> `create_app` -> `parse_batch_csv` -> `ImportBatch` -> `SqlAlchemyUnitOfWork` ->
PostgreSQL. The database fixtures come from `tests.postgres_fixtures` (shared with
`tests/integration`), so these tests follow the same Docker policy: skipped with an explicit
reason without Docker, a failure with ``REQUIRE_DOCKER=1``. They commit for real; the
`engine` fixture truncates every table at the end.
"""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.api.app import create_app
from conciliacao.domain.batch import batch_content_hash
from conciliacao.infrastructure.csv.batch_reader import DEFAULT_MAX_BYTES

pytestmark = pytest.mark.e2e

SOURCE = "ACQUIRER_A"
CSV = {"Content-Type": "text/csv"}
LEDGER_QUERY = {"source": SOURCE, "batch_type": "ledger_entries"}
LEDGER_HEADER = "transaction_id,transaction_date,gross_amount,currency"
LEDGER_CSV = f"{LEDGER_HEADER}\nTX-1,2026-03-10,100.00,BRL\nTX-2,2026-03-11,50.10,BRL\n"
LEDGER_HASH = batch_content_hash(
    SOURCE,
    [["transaction_id", "transaction_date", "gross_amount", "currency"],
     ["TX-1", "2026-03-10", "100.00", "BRL"],
     ["TX-2", "2026-03-11", "50.10", "BRL"]],
)  # fmt: skip


@pytest.fixture
def client(session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    with TestClient(create_app(session_factory)) as test_client:
        yield test_client


def _rows(engine: Engine) -> dict[str, list[tuple[object, ...]]]:
    """Every stored batch and ledger entry, read straight from the tables."""
    with engine.connect() as conn:
        batches = conn.execute(
            text("SELECT source, batch_type, content_hash FROM batches ORDER BY id")
        ).all()
        entries = conn.execute(
            text(
                "SELECT source, transaction_id, transaction_date::text, gross_amount::text, "
                "currency FROM ledger_entries ORDER BY id"
            )
        ).all()
    return {"batches": [tuple(row) for row in batches], "entries": [tuple(row) for row in entries]}


_STORED = {
    "batches": [(SOURCE, "LEDGER_ENTRIES", LEDGER_HASH)],
    "entries": [
        (SOURCE, "TX-1", "2026-03-10", "100.00", "BRL"),
        (SOURCE, "TX-2", "2026-03-11", "50.10", "BRL"),
    ],
}


def test_rn20_post_batches_stores_the_batch_and_its_records(
    client: TestClient, engine: Engine
) -> None:
    # Act
    response = client.post("/batches", params=LEDGER_QUERY, content=LEDGER_CSV, headers=CSV)
    # Assert
    assert response.status_code == 201
    assert response.json() == {
        "source": SOURCE,
        "batch_type": "ledger_entries",
        "content_hash": LEDGER_HASH,
        "created": True,
    }
    assert _rows(engine) == _STORED


def test_rn20_reimport_with_crlf_answers_200_and_writes_nothing(
    client: TestClient, engine: Engine
) -> None:
    # Arrange
    client.post("/batches", params=LEDGER_QUERY, content=LEDGER_CSV, headers=CSV)
    crlf = LEDGER_CSV.replace("\n", "\r\n").encode("utf-8")
    # Act
    response = client.post("/batches", params=LEDGER_QUERY, content=crlf, headers=CSV)
    # Assert
    assert response.status_code == 200
    assert response.json()["created"] is False
    assert response.json()["content_hash"] == LEDGER_HASH
    assert _rows(engine) == _STORED


def test_rn21_conflicting_batch_answers_409_and_writes_nothing(
    client: TestClient, engine: Engine
) -> None:
    # Arrange: TX-2 comes back with another amount, next to a new TX-3
    client.post("/batches", params=LEDGER_QUERY, content=LEDGER_CSV, headers=CSV)
    conflicting = f"{LEDGER_HEADER}\nTX-3,2026-03-12,10.00,BRL\nTX-2,2026-03-11,60.00,BRL\n"
    # Act
    response = client.post("/batches", params=LEDGER_QUERY, content=conflicting, headers=CSV)
    # Assert
    assert response.status_code == 409
    assert response.headers["content-type"] == "application/problem+json"
    assert _rows(engine) == _STORED


def test_rn41_invalid_file_answers_422_with_errors_and_writes_nothing(
    client: TestClient, engine: Engine
) -> None:
    # Arrange: line 3 has 3 decimal places
    invalid = f"{LEDGER_HEADER}\nTX-1,2026-03-10,100.00,BRL\nTX-2,2026-03-11,50.105,BRL\n"
    # Act
    response = client.post("/batches", params=LEDGER_QUERY, content=invalid, headers=CSV)
    # Assert
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["errors"] == [
        {
            "line": 3,
            "field": "gross_amount",
            "message": "amount must not have more than 2 decimal places",
        }
    ]
    assert _rows(engine) == {"batches": [], "entries": []}


def test_rn41_file_above_the_limit_answers_413_and_writes_nothing(
    client: TestClient, engine: Engine
) -> None:
    # Arrange: a valid file padded with trailing empty lines to one byte above 10 MiB
    raw = LEDGER_CSV.encode("utf-8")
    raw += b"\n" * (DEFAULT_MAX_BYTES + 1 - len(raw))
    # Act
    response = client.post("/batches", params=LEDGER_QUERY, content=raw, headers=CSV)
    # Assert
    assert response.status_code == 413
    assert response.headers["content-type"] == "application/problem+json"
    assert _rows(engine) == {"batches": [], "entries": []}


def test_rn41_transaction_id_above_128_characters_answers_422_and_writes_nothing(
    client: TestClient, engine: Engine
) -> None:
    # Arrange: before the limit, this reached the database (500 for very long keys)
    long_id = "T" * 129
    raw = f"{LEDGER_HEADER}\n{long_id},2026-03-10,100.00,BRL\n"
    # Act
    response = client.post("/batches", params=LEDGER_QUERY, content=raw, headers=CSV)
    # Assert
    assert response.status_code == 422
    assert response.json()["errors"] == [
        {
            "line": 2,
            "field": "transaction_id",
            "message": "identifier must not exceed 128 characters",
        }
    ]
    assert long_id not in response.text
    assert _rows(engine) == {"batches": [], "entries": []}


def test_rn41_transaction_id_of_128_characters_is_stored(
    client: TestClient, engine: Engine
) -> None:
    # Act
    raw = f"{LEDGER_HEADER}\n{'T' * 128},2026-03-10,100.00,BRL\n"
    response = client.post("/batches", params=LEDGER_QUERY, content=raw, headers=CSV)
    # Assert
    assert response.status_code == 201
    assert _rows(engine)["entries"] == [(SOURCE, "T" * 128, "2026-03-10", "100.00", "BRL")]
