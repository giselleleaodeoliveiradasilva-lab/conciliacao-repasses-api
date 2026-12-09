"""CSV exports end to end on a real PostgreSQL 17 (RN-16, RN-30, RN-33, RN-42, RN-43;
ADR-0020).

Everything is written through the API (contract, batches, reconciliation and a manual
adjustment) with malicious texts in the source, in a ``transaction_id``, in the reason and
in the author; then both exports are read. The clock and the identifier generator are the
deterministic fakes; the `engine` fixture truncates every table at the end.

Data (contract 1.99% + 0.50, D+2, 1 day), run at 2026-03-13 with ids from 1: ``=1+2`` paid
90.00 instead of 97.51 -> ``DIVERGENTE`` with ``VALOR`` (result 1, event 2); the adjustment
creates result 3 (``CONCILIADO``) and event 4.
"""

import csv
import io
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
import structlog
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.api.app import create_app
from conciliacao.api.dependencies import get_clock, get_id_generator
from tests.fakes.clock import FakeClock
from tests.fakes.ids import SequentialIdGenerator

pytestmark = pytest.mark.e2e

NOW = datetime(2026, 12, 1, 9, 30, 0, tzinfo=UTC)
BOM = b"\xef\xbb\xbf"
SOURCE = "@SUM(1+1)"
TRANSACTION_ID = "=1+2"
REASON = '=HYPERLINK("http://evil.example","clique")'
AUTHOR = "-ana"
UNREADABLE_DETAIL = "a stored record could not be read as a valid record; nothing was changed"


def _id(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


CONTRACT = {
    "source": SOURCE,
    "currency": "BRL",
    "fee_rate": "0.0199",
    "fixed_fee": "0.50",
    "settlement_days": 2,
    "date_tolerance_days": 1,
    "valid_from": "2026-01-01",
    "valid_until": None,
}
LEDGER_CSV = (
    "transaction_id,transaction_date,gross_amount,currency\n"
    f"{TRANSACTION_ID},2026-03-10,100.00,BRL\n"
)
SETTLEMENT_CSV = (
    "transaction_id,settlement_id,settlement_date,net_amount,currency\n"
    f"{TRANSACTION_ID},ST-1,2026-03-12,90.00,BRL\n"
)


@pytest.fixture
def client(session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    application = create_app(session_factory)
    clock = FakeClock(NOW)
    ids = SequentialIdGenerator()
    application.dependency_overrides[get_clock] = lambda: clock
    application.dependency_overrides[get_id_generator] = lambda: ids
    with TestClient(application) as test_client:
        yield test_client


def _write_everything_through_the_api(client: TestClient) -> None:
    assert client.post("/contracts", json=CONTRACT).status_code == 201
    for batch_type, body in (("ledger_entries", LEDGER_CSV), ("settlements", SETTLEMENT_CSV)):
        imported = client.post(
            "/batches",
            params={"source": SOURCE, "batch_type": batch_type},
            content=body.encode(),
            headers={"Content-Type": "text/csv"},
        )
        assert imported.status_code == 201
    run = client.post("/reconciliations", json={"reference_date": "2026-03-13"})
    assert [item["status"] for item in run.json()] == ["DIVERGENTE"]
    adjusted = client.post(
        f"/reconciliation-results/{_id(1)}/adjustments", json={"reason": REASON, "author": AUTHOR}
    )
    assert adjusted.status_code == 201


def _records(raw: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(raw[len(BOM) :].decode("utf-8"), newline="")))


def test_rn43_results_export_end_to_end_protects_texts_written_through_the_api(
    client: TestClient,
) -> None:
    # Arrange
    _write_everything_through_the_api(client)
    # Act
    response = client.get("/exports/reconciliation-results.csv")
    # Assert: status, headers, BOM and the exact bytes (only the current result, id 3)
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == (
        'attachment; filename="reconciliation-results.csv"'
    )
    assert (
        response.content
        == BOM
        + (
            '"result_id","source","transaction_id","status","discrepancies","reference_date",'
            '"previous_result_id"\r\n'
            f'"{_id(3)}","\'@SUM(1+1)","\'=1+2","CONCILIADO","","2026-03-13","{_id(1)}"\r\n'
        ).encode()
    )


def test_rn43_audit_export_end_to_end_protects_reason_and_author_written_through_the_api(
    client: TestClient,
) -> None:
    # Arrange
    _write_everything_through_the_api(client)
    listed = client.get("/audit-events").json()
    # Act
    response = client.get("/exports/audit-events.csv")
    # Assert: headers and BOM
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == 'attachment; filename="audit-events.csv"'
    assert response.content.startswith(BOM + b'"event_id","event_type",')
    # Assert: the manual event, cell by cell, with the protected texts and the JSON values
    header, automatic, manual = _records(response.content)
    assert header == list(listed[0])
    assert [automatic[0], manual[0]] == [_id(2), _id(4)]
    assert dict(zip(header, manual, strict=True)) == {
        "event_id": _id(4),
        "event_type": "AJUSTE",
        "entity_type": "RESULTADO_CONCILIACAO",
        "entity_id": _id(3),
        "previous_state": "DIVERGENTE",
        "new_state": "CONCILIADO",
        "reason": "'" + REASON,
        "author": "'-ana",
        "occurred_at": "2026-12-01T09:30:00.000000Z",
        "correlation_id": listed[1]["correlation_id"],
        "previous_hash": listed[0]["hash"],
        "hash": listed[1]["hash"],
    }
    assert b'"\'=HYPERLINK(""http://evil.example"",""clique"")"' in response.content


def test_rn43_empty_database_exports_only_the_headers(client: TestClient) -> None:
    # Act
    results = client.get("/exports/reconciliation-results.csv")
    events = client.get("/exports/audit-events.csv")
    # Assert
    assert [len(_records(results.content)), len(_records(events.content))] == [1, 1]


def _tamper(engine: Engine, table: str, statement: str, **params: object) -> None:
    """Run `statement` with the append-only trigger disabled only inside this transaction."""
    trigger = f"{table}_append_only"
    with engine.begin() as conn:
        conn.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}"))
        conn.execute(text(statement), params)
        conn.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}"))


@pytest.mark.parametrize(
    ("path", "table", "statement", "record_type", "row_id"),
    [
        pytest.param(
            "/exports/reconciliation-results.csv",
            "reconciliation_results",
            "UPDATE reconciliation_results SET reference_date = 'infinity' WHERE result_id = :id",
            "reconciliation_result",
            _id(3),
            id="results",
        ),
        pytest.param(
            "/exports/audit-events.csv",
            "audit_events",
            "UPDATE audit_events SET occurred_at = 'infinity' WHERE event_id = :id",
            "audit_event",
            _id(4),
            id="events",
        ),
    ],
)
def test_rn42_export_with_an_unreadable_row_answers_the_own_500(
    client: TestClient,
    engine: Engine,
    path: str,
    table: str,
    statement: str,
    record_type: str,
    row_id: str,
) -> None:
    # Arrange
    _write_everything_through_the_api(client)
    _tamper(engine, table, statement, id=row_id)
    # Act
    with structlog.testing.capture_logs() as logs:
        response = client.get(path)
    # Assert: the 500 of ADR-0019, as JSON Problem Details, never a partial CSV
    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    assert "content-disposition" not in response.headers
    correlation_id = response.headers["x-correlation-id"]
    assert response.json() == {
        "type": "about:blank",
        "title": "Internal Server Error",
        "status": 500,
        "detail": UNREADABLE_DETAIL,
        "instance": f"urn:uuid:{correlation_id}",
    }
    assert row_id not in response.text
    (log,) = [entry for entry in logs if entry["event"] == "unreadable_stored_record"]
    assert (log["correlation_id"], log["record_type"], log["record_id"]) == (
        correlation_id,
        record_type,
        row_id,
    )
