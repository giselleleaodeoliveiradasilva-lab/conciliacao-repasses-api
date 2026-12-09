"""Manual actions end to end on a real PostgreSQL 17 (RN-14, RN-22, RN-30 to RN-33; ADR-0018).

HTTP -> `create_app` -> `AdjustResult` / `ResolveDuplicate` / `ReverseResult` /
`GetReconciliationResult` (and `RunIdempotently` with ``Idempotency-Key``) ->
`SqlAlchemyUnitOfWork` -> PostgreSQL. Everything goes through the API: the contract and the
batches are imported, the reconciliation is run, then each action. The clock and the
identifier generator are the deterministic fakes; the `engine` fixture truncates every table
at the end.

Data (contract 1.99% + 0.50, D+2, 1 day), run at 2026-03-13 with ids from 1: TX-1 pair ->
``CONCILIADO`` (result 1, event 2); TX-2 paid 90.00 instead of 97.51 -> ``DIVERGENTE`` with
``VALOR`` (result 3, event 4); TX-3 with two settlements -> ``DUPLICADO`` (result 5, event 6).
"""

import hashlib
import json
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.api.app import create_app
from conciliacao.api.dependencies import get_clock, get_id_generator
from conciliacao.infrastructure.db.repositories import RECONCILIATION_RUN_LOCK_KEY
from tests.fakes.clock import FakeClock
from tests.fakes.ids import SequentialIdGenerator

pytestmark = pytest.mark.e2e

NOW = datetime(2026, 12, 1, 9, 30, 0, tzinfo=UTC)
REASON = "Correção após conferência — operação nº 42"
AUTHOR = "ana.souza"
BODY = {"reason": REASON, "author": AUTHOR}
INTACT = {"intact": True, "event_id": None, "position": None, "issue": None}
WAIT_SECONDS = 10.0
RESULT_TIMEOUT_SECONDS = 30.0


def _id(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


CONTRACT = {
    "source": "ACQUIRER_A",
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
    "TX-1,2026-03-10,100.00,BRL\n"
    "TX-2,2026-03-10,100.00,BRL\n"
    "TX-3,2026-03-10,100.00,BRL\n"
)
SETTLEMENT_CSV = (
    "transaction_id,settlement_id,settlement_date,net_amount,currency\n"
    "TX-1,ST-1,2026-03-12,97.51,BRL\n"
    "TX-2,ST-2,2026-03-12,90.00,BRL\n"
    "TX-3,ST-3A,2026-03-12,97.51,BRL\n"
    "TX-3,ST-3B,2026-03-12,97.51,BRL\n"
)


class _PausingClock:
    """`Clock` that, once armed, pauses on its next call only (inside the effect of a manual
    action, with every lock held); other calls answer at once."""

    def __init__(self) -> None:
        self.reached = threading.Event()
        self.release = threading.Event()
        self._armed = False
        self._lock = threading.Lock()

    def arm(self) -> None:
        self._armed = True

    def now(self) -> datetime:
        with self._lock:
            pause, self._armed = self._armed, False
        if pause:
            self.reached.set()
            if not self.release.wait(RESULT_TIMEOUT_SECONDS):
                raise TimeoutError("the paused request was never released")
        return NOW


def _app(session_factory: sessionmaker[Session], clock: object) -> FastAPI:
    application = create_app(session_factory)
    ids = SequentialIdGenerator()
    application.dependency_overrides[get_clock] = lambda: clock
    application.dependency_overrides[get_id_generator] = lambda: ids
    return application


@pytest.fixture
def app(session_factory: sessionmaker[Session]) -> FastAPI:
    return _app(session_factory, FakeClock(NOW))


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def _import_and_run(client: TestClient) -> None:
    assert client.post("/contracts", json=CONTRACT).status_code == 201
    for batch_type, csv in (("ledger_entries", LEDGER_CSV), ("settlements", SETTLEMENT_CSV)):
        imported = client.post(
            "/batches",
            params={"source": "ACQUIRER_A", "batch_type": batch_type},
            content=csv.encode(),
            headers={"Content-Type": "text/csv"},
        )
        assert imported.status_code == 201
    run = client.post("/reconciliations", json={"reference_date": "2026-03-13"})
    assert [item["status"] for item in run.json()] == ["CONCILIADO", "DIVERGENTE", "DUPLICADO"]


def _count(engine: Engine, table: str) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())  # noqa: S608


def _recomputed_hash(event: dict[str, Any]) -> str:
    """RN-33, written here independently of the application: SHA-256 of the previous hash
    followed by the canonical JSON of every field but ``hash``."""
    fields = {name: value for name, value in event.items() if name != "hash"}
    canonical = json.dumps(fields, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256((event["previous_hash"] + canonical).encode("utf-8")).hexdigest()


@pytest.mark.parametrize(
    ("action", "original", "body", "expected", "event_type"),
    [
        pytest.param(
            "adjustments",
            ("TX-2", 3, "DIVERGENTE", ["VALOR"]),
            BODY,
            ("CONCILIADO", []),
            "AJUSTE",
            id="adjustment",
        ),
        pytest.param(
            "resolutions",
            ("TX-3", 5, "DUPLICADO", ["DUPLICIDADE"]),
            {**BODY, "new_status": "DIVERGENTE", "discrepancies": ["PRAZO", "VALOR"]},
            ("DIVERGENTE", ["VALOR", "PRAZO"]),
            "RESOLUCAO",
            id="resolution",
        ),
        pytest.param(
            "reversals",
            ("TX-1", 1, "CONCILIADO", []),
            BODY,
            ("PENDENTE", []),
            "ESTORNO",
            id="reversal",
        ),
    ],
)
def test_rn30_rn31_rn33_each_action_through_http_keeps_the_original_and_the_chain(
    client: TestClient,
    action: str,
    original: tuple[str, int, str, list[str]],
    body: dict[str, Any],
    expected: tuple[str, list[str]],
    event_type: str,
) -> None:
    # Arrange: import and run (ids 1 to 6); the action takes ids 7 (result) and 8 (event)
    _import_and_run(client)
    transaction_id, original_n, original_status, original_discrepancies = original
    # Act
    response = client.post(f"/reconciliation-results/{_id(original_n)}/{action}", json=body)
    old = client.get(f"/reconciliation-results/{_id(original_n)}")
    new = client.get(f"/reconciliation-results/{_id(7)}")
    listed = client.get("/reconciliation-results")
    events = client.get("/audit-events").json()
    verification = client.get("/audit-events/verification")
    # Assert: the new result in the answer and by id; the original preserved and consultable
    new_result = {
        "result_id": _id(7),
        "source": "ACQUIRER_A",
        "transaction_id": transaction_id,
        "status": expected[0],
        "discrepancies": expected[1],
        "reference_date": "2026-03-13",
        "previous_result_id": _id(original_n),
    }
    assert response.status_code == 201
    assert response.json() == new_result
    assert new.json() == new_result
    assert old.status_code == 200
    assert old.json() == {
        "result_id": _id(original_n),
        "source": "ACQUIRER_A",
        "transaction_id": transaction_id,
        "status": original_status,
        "discrepancies": original_discrepancies,
        "reference_date": "2026-03-13",
        "previous_result_id": None,
    }
    assert new_result in listed.json()
    # Assert: the manual event, with the correlation id of the request, chained (RN-33)
    manual = events[-1]
    assert {key: manual[key] for key in manual if key != "hash"} == {
        "event_id": _id(8),
        "event_type": event_type,
        "entity_type": "RESULTADO_CONCILIACAO",
        "entity_id": _id(7),
        "previous_state": original_status,
        "new_state": expected[0],
        "reason": REASON,
        "author": AUTHOR,
        "occurred_at": "2026-12-01T09:30:00.000000Z",
        "correlation_id": response.headers["x-correlation-id"],
        "previous_hash": events[-2]["hash"],
    }
    assert [_recomputed_hash(event) for event in events] == [event["hash"] for event in events]
    assert verification.json() == INTACT


def test_rn30_errors_through_http_write_nothing(client: TestClient, engine: Engine) -> None:
    # Arrange
    _import_and_run(client)
    counts = (_count(engine, "reconciliation_results"), _count(engine, "audit_events"))
    # Act
    not_found = client.post(f"/reconciliation-results/{_id(77)}/adjustments", json=BODY)
    forbidden = client.post(f"/reconciliation-results/{_id(1)}/adjustments", json=BODY)
    invalid = client.post(
        f"/reconciliation-results/{_id(3)}/adjustments", json={**BODY, "author": "sistema"}
    )
    # Assert
    assert (not_found.status_code, forbidden.status_code, invalid.status_code) == (404, 409, 422)
    assert (_count(engine, "reconciliation_results"), _count(engine, "audit_events")) == counts
    assert client.get("/audit-events/verification").json() == INTACT


def test_rn22_action_replay_with_a_key_on_postgresql(client: TestClient, engine: Engine) -> None:
    # Arrange
    _import_and_run(client)
    headers = {"Idempotency-Key": "e2e-adjust-1"}
    url = f"/reconciliation-results/{_id(3)}/adjustments"
    # Act
    first = client.post(url, json=BODY, headers=headers)
    replay = client.post(url, json=BODY, headers=headers)
    # Assert
    assert (first.status_code, replay.status_code) == (201, 201)
    assert replay.content == first.content
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT route, response_status FROM idempotency_keys ORDER BY id")
        ).all()
    assert [tuple(row) for row in rows] == [(f"POST {url}", 201)]
    assert _count(engine, "reconciliation_results") == 4


# ---------------------------------------------------------------- concurrency


def _waited_locks(engine: Engine) -> list[tuple[str, int | None]]:
    """Locks some backend waits for: lock type and, for advisory locks, the 64-bit key."""
    query = text(
        "SELECT locktype, CASE WHEN locktype = 'advisory' "
        "THEN (classid::bigint << 32) | objid::bigint END FROM pg_locks WHERE NOT granted"
    )
    with engine.connect() as conn:
        return [(str(row[0]), row[1]) for row in conn.execute(query).all()]


def _wait_until_a_request_waits_on_a_lock(engine: Engine) -> list[tuple[str, int | None]]:
    """Block until the second request waits on a lock held by the first; return the locks.

    Proves the second request reached the database while the first was still open.
    """
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        waited = _waited_locks(engine)
        if waited:
            return waited
        time.sleep(0.05)
    pytest.fail("the concurrent request never blocked on the first one")


def _concurrent_posts(
    session_factory: sessionmaker[Session],
    engine: Engine,
    url: str,
    first_key: str,
    second_key: str,
) -> tuple[Any, Any, list[tuple[str, int | None]]]:
    """POST `url` twice; the second starts while the first holds its locks, uncommitted."""
    clock = _PausingClock()
    application = _app(session_factory, clock)
    with TestClient(application) as setup:
        _import_and_run(setup)
    clock.arm()
    with ThreadPoolExecutor(max_workers=2) as executor:
        try:
            first = executor.submit(
                TestClient(application).post, url, json=BODY, headers={"Idempotency-Key": first_key}
            )
            if not clock.reached.wait(WAIT_SECONDS):
                pytest.fail("the first request never reached its pause point")
            second = executor.submit(
                TestClient(application).post,
                url,
                json=BODY,
                headers={"Idempotency-Key": second_key},
            )
            waited = _wait_until_a_request_waits_on_a_lock(engine)
        finally:
            clock.release.set()
        return first.result(RESULT_TIMEOUT_SECONDS), second.result(RESULT_TIMEOUT_SECONDS), waited


def test_rn22_concurrent_requests_with_the_same_key_store_one_result(
    session_factory: sessionmaker[Session], engine: Engine
) -> None:
    # Act: the second waits on the key row of the first, then replays its response
    first, second, waited = _concurrent_posts(
        session_factory,
        engine,
        f"/reconciliation-results/{_id(3)}/adjustments",
        "same-key",
        "same-key",
    )
    # Assert: it waited on the uncommitted key row (the transaction of the first), not on
    # the run lock: the row of the key comes before RECONRUN
    assert waited == [("transactionid", None)]
    assert (first.status_code, second.status_code) == (201, 201)
    assert second.content == first.content
    assert _count(engine, "reconciliation_results") == 4
    assert _count(engine, "idempotency_keys") == 1
    with engine.connect() as conn:
        adjustments = conn.execute(
            text("SELECT count(*) FROM audit_events WHERE event_type = 'AJUSTE'")
        ).scalar_one()
    assert adjustments == 1


def test_rn22_rn30_concurrent_actions_with_different_keys_answer_201_and_409(
    session_factory: sessionmaker[Session], engine: Engine
) -> None:
    # Act: the second waits on the run lock, then finds result 3 no longer current
    first, second, waited = _concurrent_posts(
        session_factory,
        engine,
        f"/reconciliation-results/{_id(3)}/adjustments",
        "key-a",
        "key-b",
    )
    # Assert: one 201, one 409 (not stored: only the first key remains)
    assert waited == [("advisory", RECONCILIATION_RUN_LOCK_KEY)]
    assert first.status_code == 201
    assert second.status_code == 409
    assert second.json()["detail"] == (
        "the reconciliation result is not the current result of its key, or it changed "
        "meanwhile; nothing was stored"
    )
    assert _count(engine, "reconciliation_results") == 4
    with engine.connect() as conn:
        keys = conn.execute(text("SELECT idempotency_key FROM idempotency_keys")).scalars().all()
    assert keys == ["key-a"]
