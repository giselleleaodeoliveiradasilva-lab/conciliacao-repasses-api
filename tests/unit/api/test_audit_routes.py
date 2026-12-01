"""Route tests of ``GET /audit-events`` and ``GET /audit-events/verification`` with fakes.

Rules: RN-31 (every field of the event is exposed, the instant in UTC), RN-33 (the trail in
insertion order, which is the chain order; the verification reports the chain as intact or
the first inconsistent event with its reason, always as a 200 report), RN-40 (instants in
ISO 8601 UTC, with microseconds and ``Z``, the format of the canonical JSON), RN-41 (no query
parameters) and RN-42 (errors as RFC 9457 Problem Details).
"""

import hashlib
import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from conciliacao.api.app import create_app
from conciliacao.api.dependencies import get_unit_of_work
from conciliacao.application.audit import (
    AppendAuditEvent,
    AuditChainIssue,
    AuditChainVerification,
    NewAuditEvent,
    canonical_json,
)
from conciliacao.domain.audit import (
    GENESIS_HASH,
    SYSTEM_AUTHOR,
    AuditEntityType,
    AuditEvent,
    AuditEventType,
)
from conciliacao.domain.reconciliation import ReconciliationStatus
from tests.builders import make_audit_event
from tests.fakes.clock import FakeClock
from tests.fakes.ids import SequentialIdGenerator
from tests.fakes.unit_of_work import FakeUnitOfWork

PROBLEM_KEYS = {"type", "title", "status", "detail", "instance"}
INTACT = {"intact": True, "event_id": None, "position": None, "issue": None}


@pytest.fixture
def uow() -> FakeUnitOfWork:
    return FakeUnitOfWork()


@pytest.fixture
def client(uow: FakeUnitOfWork) -> Iterator[TestClient]:
    # The session factory is never used: the unit of work is overridden by the fake.
    application = create_app(sessionmaker())
    application.dependency_overrides[get_unit_of_work] = lambda: uow
    with TestClient(application) as test_client:
        yield test_client


def _store(uow: FakeUnitOfWork, *events: AuditEvent) -> None:
    """Store `events` as given, bypassing the chaining (to build tampered chains)."""
    with uow:
        for event in events:
            uow.audit_events.add(event)
        uow.commit()


def _append(uow: FakeUnitOfWork, *changes: NewAuditEvent) -> tuple[AuditEvent, ...]:
    """Append `changes` correctly chained, as the use cases do."""
    append = AppendAuditEvent(
        FakeClock(datetime(2026, 11, 30, 12, 0, tzinfo=UTC)), SequentialIdGenerator(start=50)
    )
    with uow:
        events = tuple(append.apply(uow, change) for change in changes)
        uow.commit()
    return events


_AUTOMATIC = NewAuditEvent(
    event_type=AuditEventType.TRANSICAO_AUTOMATICA,
    entity_type=AuditEntityType.RESULTADO_CONCILIACAO,
    entity_id=UUID(int=10, version=4),
    previous_state=ReconciliationStatus.PENDENTE,
    new_state=ReconciliationStatus.DIVERGENTE,
    reason=None,
    author=SYSTEM_AUTHOR,
    correlation_id=UUID(int=99, version=4),
)


def _assert_problem(response: Any, status: int) -> dict[str, Any]:
    assert response.status_code == status
    assert response.headers["content-type"] == "application/problem+json"
    body: dict[str, Any] = response.json()
    assert body.keys() == PROBLEM_KEYS
    assert body["instance"] == f"urn:uuid:{response.headers['x-correlation-id']}"
    return body


# ================================================================ GET /audit-events


def test_rn31_empty_trail_is_an_empty_list(client: TestClient) -> None:
    # Act
    response = client.get("/audit-events")
    # Assert
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == []


def test_rn31_rn40_every_field_of_the_event_is_exposed(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: a manual event (all fields filled) stored as given
    event = make_audit_event(
        event_id=UUID("3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b"),
        event_type=AuditEventType.AJUSTE,
        entity_id=UUID("7e6d5c4b-3a29-4180-9f7e-6d5c4b3a2918"),
        previous_state=ReconciliationStatus.DIVERGENTE,
        new_state=ReconciliationStatus.CONCILIADO,
        reason="diferença aceita pela área financeira",
        author="analista",
        occurred_at=datetime(2026, 11, 30, 12, 34, 56, 123456, tzinfo=UTC),
        correlation_id=UUID("9b2f6c1e-4d3a-4f8b-9c7d-1e2f3a4b5c6d"),
        previous_hash=GENESIS_HASH,
        hash="ab" * 32,
    )
    _store(uow, event)
    # Act
    response = client.get("/audit-events")
    # Assert
    assert response.json() == [
        {
            "event_id": "3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b",
            "event_type": "AJUSTE",
            "entity_type": "RESULTADO_CONCILIACAO",
            "entity_id": "7e6d5c4b-3a29-4180-9f7e-6d5c4b3a2918",
            "previous_state": "DIVERGENTE",
            "new_state": "CONCILIADO",
            "reason": "diferença aceita pela área financeira",
            "author": "analista",
            "occurred_at": "2026-11-30T12:34:56.123456Z",
            "correlation_id": "9b2f6c1e-4d3a-4f8b-9c7d-1e2f3a4b5c6d",
            "previous_hash": "0" * 64,
            "hash": "ab" * 32,
        }
    ]


def test_rn31_automatic_event_has_null_previous_state_and_reason(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    _store(uow, make_audit_event(previous_state=None, reason=None))
    # Act
    (item,) = client.get("/audit-events").json()
    # Assert
    assert (item["event_type"], item["previous_state"], item["reason"], item["author"]) == (
        "TRANSICAO_AUTOMATICA",
        None,
        None,
        "sistema",
    )


@pytest.mark.parametrize(
    ("occurred_at", "shown"),
    [
        pytest.param(
            datetime(2026, 11, 30, 12, 0, tzinfo=UTC), "2026-11-30T12:00:00.000000Z", id="whole"
        ),
        pytest.param(
            datetime(2026, 11, 30, 9, 0, 0, 1, tzinfo=timezone(timedelta(hours=-3))),
            "2026-11-30T12:00:00.000001Z",
            id="other-offset-in-utc",
        ),
        pytest.param(
            datetime(1, 1, 1, tzinfo=UTC), "0001-01-01T00:00:00.000000Z", id="four-year-digits"
        ),
    ],
)
def test_rn40_instant_is_iso_8601_utc_with_microseconds_and_z(
    client: TestClient, uow: FakeUnitOfWork, occurred_at: datetime, shown: str
) -> None:
    # Arrange
    _store(uow, make_audit_event(occurred_at=occurred_at))
    # Act
    (item,) = client.get("/audit-events").json()
    # Assert
    assert item["occurred_at"] == shown


def _client_side_hash(item: dict[str, Any]) -> str:
    """Recompute the hash of one item of ``GET /audit-events`` as a client would (RN-33).

    Field mapping between the response and the canonical JSON of `canonical_json`
    (application/audit.py): identical names and formats, so every field of the item except
    ``hash`` is used as is. Enums are already their values, UUIDs the lowercase hyphenated
    text, ``occurred_at`` the canonical instant (``...T12:00:00.000000Z``) and absent values
    ``null``. Then sorted keys, no spaces, UTF-8 without ``\\uXXXX`` escapes.
    """
    fields = {key: value for key, value in item.items() if key != "hash"}
    canonical = json.dumps(fields, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256((item["previous_hash"] + canonical).encode("utf-8")).hexdigest()


def test_rn33_client_recomputes_every_hash_from_the_listed_fields(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: events chained by the real use case; the first instant has zero microseconds
    # (6 zeros in the canonical text), the second has 1500, and the manual reason has
    # non-ASCII characters
    manual = replace(
        _AUTOMATIC,
        event_type=AuditEventType.AJUSTE,
        previous_state=ReconciliationStatus.DIVERGENTE,
        new_state=ReconciliationStatus.CONCILIADO,
        reason="diferença aceita pela área financeira",
        author="analista",
    )
    clock = FakeClock(datetime(2026, 11, 30, 12, 0, tzinfo=UTC), step=timedelta(microseconds=1500))
    append = AppendAuditEvent(clock, SequentialIdGenerator(start=50))
    with uow:
        stored = (append.apply(uow, _AUTOMATIC), append.apply(uow, manual))
        uow.commit()
    # Act
    items = client.get("/audit-events").json()
    # Assert: the response has exactly the canonical fields plus the hash, and each hash
    # recomputed from the response is the stored one
    assert [item["occurred_at"] for item in items] == [
        "2026-11-30T12:00:00.000000Z",
        "2026-11-30T12:00:00.001500Z",
    ]
    for item, event in zip(items, stored, strict=True):
        assert set(item) - {"hash"} == set(json.loads(canonical_json(event)))
        assert _client_side_hash(item) == item["hash"] == event.hash


def test_rn33_events_are_listed_in_insertion_order(client: TestClient, uow: FakeUnitOfWork) -> None:
    # Arrange: identifiers deliberately decreasing, so a sort by id would show it
    _store(
        uow,
        make_audit_event(event_id=UUID(int=3, version=4)),
        make_audit_event(event_id=UUID(int=1, version=4)),
        make_audit_event(event_id=UUID(int=2, version=4)),
    )
    # Act
    response = client.get("/audit-events")
    # Assert
    assert [item["event_id"][-1] for item in response.json()] == ["3", "1", "2"]


# ================================================================ GET /audit-events/verification


def test_rn33_empty_chain_is_reported_intact(client: TestClient) -> None:
    # Act
    response = client.get("/audit-events/verification")
    # Assert
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == INTACT


def test_rn33_chain_built_by_the_application_is_reported_intact(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    _append(uow, _AUTOMATIC, _AUTOMATIC)
    # Act
    response = client.get("/audit-events/verification")
    # Assert
    assert (response.status_code, response.json()) == (200, INTACT)


def test_rn33_tampered_hash_is_reported_as_a_200_report(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: genesis link right, but "ab" * 32 is not the hash of the content
    _store(uow, make_audit_event(event_id=UUID(int=7, version=4)))
    # Act
    response = client.get("/audit-events/verification")
    # Assert: a report, not an error
    assert response.status_code == 200
    assert response.json() == {
        "intact": False,
        "event_id": "00000000-0000-4000-8000-000000000007",
        "position": 1,
        "issue": "HASH_MISMATCH",
    }


def test_rn33_first_event_without_genesis_hash_is_reported(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    _store(uow, make_audit_event(event_id=UUID(int=7, version=4), previous_hash="cd" * 32))
    # Act
    response = client.get("/audit-events/verification")
    # Assert
    assert response.json() == {
        "intact": False,
        "event_id": "00000000-0000-4000-8000-000000000007",
        "position": 1,
        "issue": "INVALID_GENESIS",
    }


def test_rn33_broken_link_in_the_middle_is_reported_at_its_position(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: two correct events, then one that does not point to the second
    _append(uow, _AUTOMATIC, _AUTOMATIC)
    _store(uow, make_audit_event(event_id=UUID(int=8, version=4), previous_hash="cd" * 32))
    # Act
    response = client.get("/audit-events/verification")
    # Assert
    assert response.json() == {
        "intact": False,
        "event_id": "00000000-0000-4000-8000-000000000008",
        "position": 3,
        "issue": "PREVIOUS_HASH_MISMATCH",
    }


def test_rn33_unreadable_row_is_reported_as_invalid_content(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange: the fakes never hold unreadable rows (only the database does), so the use
    # case answers it directly; the PostgreSQL case is in tests/e2e
    verification = AuditChainVerification(
        intact=False,
        event_id=UUID(int=9, version=4),
        position=2,
        issue=AuditChainIssue.INVALID_CONTENT,
    )
    monkeypatch.setattr(
        "conciliacao.api.routes.audit.VerifyAuditChain.execute", lambda self: verification
    )
    # Act
    response = client.get("/audit-events/verification")
    # Assert
    assert response.json() == {
        "intact": False,
        "event_id": "00000000-0000-4000-8000-000000000009",
        "position": 2,
        "issue": "INVALID_CONTENT",
    }


# ================================================================ query parameters


@pytest.mark.parametrize("path", ["/audit-events", "/audit-events/verification"])
@pytest.mark.parametrize(
    ("query", "detail"),
    [
        ("limit=10", "invalid request: query.limit: Extra inputs are not permitted"),
        ("a=1&a=2", "invalid request: query.a: Extra inputs are not permitted"),
    ],
)
def test_rn41_any_query_parameter_answers_422(
    client: TestClient, path: str, query: str, detail: str
) -> None:
    # Act
    response = client.get(f"{path}?{query}")
    # Assert
    problem = _assert_problem(response, 422)
    assert problem["detail"] == detail


@pytest.mark.parametrize("path", ["/audit-events", "/audit-events/verification"])
def test_rn32_audit_routes_are_read_only(client: TestClient, path: str) -> None:
    # Act
    response = client.post(path, json={})
    # Assert
    _assert_problem(response, 405)
