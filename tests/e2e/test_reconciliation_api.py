"""Reconciliation and audit routes end to end on a real PostgreSQL 17 (RN-16, RN-23, RN-30
to RN-33, RN-40, RN-42).

HTTP -> `create_app` -> `RunReconciliation` / `ListReconciliationResults` /
`ListAuditEvents` / `VerifyAuditChain` -> `SqlAlchemyUnitOfWork` -> PostgreSQL. The clock
and the identifier generator are the deterministic fakes (no real clock); the correlation id
is the one the API generates for each request. Same Docker policy as `tests/integration`
(shared fixtures in `tests.postgres_fixtures`); the `engine` fixture truncates every table at
the end.

Data: contract fee 1.99% + 0.50, D+2, tolerance of 1 day; TX-1 entry of 2026-03-10 (gross
100.00, expected net 97.51 on 2026-03-12) with its settlement of 97.51 on 2026-03-12
(``CONCILIADO``); TX-2 entry without settlement (``PENDENTE`` up to 2026-03-13, then
``DIVERGENTE`` with ``ORFAO_INTERNO``). Identifiers: result TX-1 = 1, its event = 2, result
TX-2 = 3; in the second run, result TX-2 = 4 and its event = 5.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
import structlog
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.api.app import create_app
from conciliacao.api.dependencies import get_clock, get_id_generator
from conciliacao.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWork
from tests.builders import make_contract, make_ledger_entry, make_settlement
from tests.fakes.clock import FakeClock
from tests.fakes.ids import SequentialIdGenerator

pytestmark = pytest.mark.e2e

NOW = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
LAST_DAY = "2026-03-13"
DAY_AFTER = "2026-03-14"
ID1 = "00000000-0000-4000-8000-000000000001"
ID2 = "00000000-0000-4000-8000-000000000002"
ID3 = "00000000-0000-4000-8000-000000000003"
ID4 = "00000000-0000-4000-8000-000000000004"
ID5 = "00000000-0000-4000-8000-000000000005"
INTACT = {"intact": True, "event_id": None, "position": None, "issue": None}
_TRIGGER = "audit_events_append_only"


@pytest.fixture
def client(session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    application = create_app(session_factory)
    clock = FakeClock(NOW)
    ids = SequentialIdGenerator()
    application.dependency_overrides[get_clock] = lambda: clock
    application.dependency_overrides[get_id_generator] = lambda: ids
    with TestClient(application) as test_client:
        yield test_client


@pytest.fixture
def seeded(session_factory: sessionmaker[Session]) -> None:
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        uow.contracts.add(make_contract())
        uow.ledger_entries.add(make_ledger_entry())
        uow.ledger_entries.add(make_ledger_entry(transaction_id="TX-2"))
        uow.settlements.add(make_settlement())
        uow.commit()


def _run(client: TestClient, reference_date: str) -> Any:
    return client.post("/reconciliations", json={"reference_date": reference_date})


def _count(engine: Engine, table: str) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())  # noqa: S608


def _tamper(engine: Engine, statement: str, **params: object) -> None:
    """Run `statement` with the append-only trigger disabled only inside this transaction."""
    with engine.begin() as conn:
        conn.execute(text(f"ALTER TABLE audit_events DISABLE TRIGGER {_TRIGGER}"))
        conn.execute(text(statement), params)
        conn.execute(text(f"ALTER TABLE audit_events ENABLE TRIGGER {_TRIGGER}"))


@pytest.mark.usefixtures("seeded")
def test_rn23_rn31_post_reconciliations_persists_results_and_events_end_to_end(
    client: TestClient, engine: Engine
) -> None:
    # Act
    response = _run(client, LAST_DAY)
    # Assert
    assert response.status_code == 200
    assert response.json() == [
        {
            "source": "ACQUIRER_A",
            "transaction_id": "TX-1",
            "status": "CONCILIADO",
            "outcome": "CREATED",
        },
        {
            "source": "ACQUIRER_A",
            "transaction_id": "TX-2",
            "status": "PENDENTE",
            "outcome": "CREATED",
        },
    ]
    assert (_count(engine, "reconciliation_results"), _count(engine, "audit_events")) == (2, 1)
    with engine.connect() as conn:
        correlation_id = conn.execute(
            text("SELECT correlation_id::text FROM audit_events")
        ).scalar()
    assert correlation_id == response.headers["x-correlation-id"]


@pytest.mark.usefixtures("seeded")
def test_rn23_rerun_through_http_writes_nothing(client: TestClient, engine: Engine) -> None:
    # Arrange
    _run(client, LAST_DAY)
    # Act
    response = _run(client, LAST_DAY)
    # Assert
    assert [item["outcome"] for item in response.json()] == ["UNCHANGED", "UNCHANGED"]
    assert (_count(engine, "reconciliation_results"), _count(engine, "audit_events")) == (2, 1)


@pytest.mark.usefixtures("seeded")
def test_rn30_rn31_rn33_post_then_get_results_events_and_an_intact_chain(
    client: TestClient,
) -> None:
    # Arrange
    first = _run(client, LAST_DAY)
    second = _run(client, DAY_AFTER)
    # Act
    results = client.get("/reconciliation-results")
    events = client.get("/audit-events")
    verification = client.get("/audit-events/verification")
    # Assert: only the current result of each key; result 3 (TX-2 PENDENTE) is history
    assert results.status_code == 200
    assert results.json() == [
        {
            "result_id": ID1,
            "source": "ACQUIRER_A",
            "transaction_id": "TX-1",
            "status": "CONCILIADO",
            "discrepancies": [],
            "reference_date": LAST_DAY,
            "previous_result_id": None,
        },
        {
            "result_id": ID4,
            "source": "ACQUIRER_A",
            "transaction_id": "TX-2",
            "status": "DIVERGENTE",
            "discrepancies": ["ORFAO_INTERNO"],
            "reference_date": DAY_AFTER,
            "previous_result_id": ID3,
        },
    ]
    # Assert: two automatic events, in insertion order, chained from the genesis hash
    assert events.status_code == 200
    first_event, second_event = events.json()
    assert {key: first_event[key] for key in first_event if key != "hash"} == {
        "event_id": ID2,
        "event_type": "TRANSICAO_AUTOMATICA",
        "entity_type": "RESULTADO_CONCILIACAO",
        "entity_id": ID1,
        "previous_state": None,
        "new_state": "CONCILIADO",
        "reason": None,
        "author": "sistema",
        "occurred_at": "2026-11-30T12:00:00.000000Z",
        "correlation_id": first.headers["x-correlation-id"],
        "previous_hash": "0" * 64,
    }
    assert {key: second_event[key] for key in second_event if key != "hash"} == {
        "event_id": ID5,
        "event_type": "TRANSICAO_AUTOMATICA",
        "entity_type": "RESULTADO_CONCILIACAO",
        "entity_id": ID4,
        "previous_state": "PENDENTE",
        "new_state": "DIVERGENTE",
        "reason": None,
        "author": "sistema",
        "occurred_at": "2026-11-30T12:00:00.000000Z",
        "correlation_id": second.headers["x-correlation-id"],
        "previous_hash": first_event["hash"],
    }
    assert verification.status_code == 200
    assert verification.json() == INTACT


@pytest.mark.usefixtures("seeded")
def test_rn33_tampered_event_appears_in_the_verification_through_http(
    client: TestClient, engine: Engine
) -> None:
    # Arrange: two events, then the reason of the second is changed behind the application
    _run(client, LAST_DAY)
    _run(client, DAY_AFTER)
    _tamper(engine, "UPDATE audit_events SET reason = 'alterado' WHERE event_id = :id", id=ID5)
    # Act
    response = client.get("/audit-events/verification")
    # Assert: a 200 report pointing at the tampered event
    assert response.status_code == 200
    assert response.json() == {
        "intact": False,
        "event_id": ID5,
        "position": 2,
        "issue": "HASH_MISMATCH",
    }


@pytest.mark.usefixtures("seeded")
def test_rn33_unreadable_row_appears_as_invalid_content_through_http(
    client: TestClient, engine: Engine
) -> None:
    # Arrange: an instant Python cannot represent, written behind the application
    _run(client, LAST_DAY)
    _tamper(engine, "UPDATE audit_events SET occurred_at = 'infinity' WHERE event_id = :id", id=ID2)
    # Act
    response = client.get("/audit-events/verification")
    # Assert
    assert response.json() == {
        "intact": False,
        "event_id": ID2,
        "position": 1,
        "issue": "INVALID_CONTENT",
    }


@pytest.mark.usefixtures("seeded")
def test_rn42_listing_with_an_unreadable_row_answers_a_generic_500(
    client: TestClient, engine: Engine
) -> None:
    # Arrange: the same unreadable row; ListAuditEvents still reads by `list_all`, which
    # raises (pending in ADR-0016), while the verification points at it
    _run(client, LAST_DAY)
    _tamper(engine, "UPDATE audit_events SET occurred_at = 'infinity' WHERE event_id = :id", id=ID2)
    counts = (_count(engine, "reconciliation_results"), _count(engine, "audit_events"))
    # Act
    with structlog.testing.capture_logs() as logs:
        response = client.get("/audit-events")
    # Assert: generic Problem Details 500 with the correlation id; nothing of the row echoed
    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    correlation_id = response.headers["x-correlation-id"]
    assert response.json() == {
        "type": "about:blank",
        "title": "Internal Server Error",
        "status": 500,
        "detail": "an unexpected error occurred",
        "instance": f"urn:uuid:{correlation_id}",
    }
    assert ID2 not in response.text
    assert "infinity" not in response.text
    (error_log,) = [log for log in logs if log["event"] == "unhandled_error"]
    assert error_log["correlation_id"] == correlation_id
    # Assert: nothing was written
    assert (_count(engine, "reconciliation_results"), _count(engine, "audit_events")) == counts


def test_rn30_empty_database_lists_nothing(client: TestClient) -> None:
    # Act
    results = client.get("/reconciliation-results")
    events = client.get("/audit-events")
    verification = client.get("/audit-events/verification")
    # Assert
    assert (results.json(), events.json(), verification.json()) == ([], [], INTACT)
