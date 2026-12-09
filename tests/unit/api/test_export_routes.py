"""Route tests of ``GET /exports/reconciliation-results.csv`` and
``GET /exports/audit-events.csv`` with fakes (RN-16, RN-30, RN-33, RN-41 to RN-43; ADR-0020).

The two exports carry the same rows as the JSON listings (``GET /reconciliation-results``:
the current result of each key, in key order; ``GET /audit-events``: every event in insertion
order), with the same columns, as a CSV protected by RN-43: UTF-8 with BOM, every cell quoted,
CRLF, ``text/csv; charset=utf-8`` and a fixed attachment name. No query parameters (422), as
the JSON listings; an unreadable stored row answers the own 500 of ADR-0019.
"""

import csv
import io
from collections.abc import Iterator
from typing import Any, NoReturn
from uuid import UUID

import pytest
import structlog
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from conciliacao.api.app import create_app
from conciliacao.api.dependencies import get_unit_of_work
from conciliacao.application.ports import StoredRecordType, UnreadableStoredRecordError
from conciliacao.domain.audit import AuditEvent, AuditEventType
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.reconciliation import ReconciliationStatus
from conciliacao.domain.stored_result import StoredReconciliationResult
from tests.builders import make_audit_event, make_stored_result
from tests.fakes.repositories import (
    InMemoryAuditEventRepository,
    InMemoryReconciliationResultRepository,
)
from tests.fakes.unit_of_work import FakeUnitOfWork

BOM = b"\xef\xbb\xbf"
RESULTS = "/exports/reconciliation-results.csv"
EVENTS = "/exports/audit-events.csv"
RESULTS_HEADER = (
    b'"result_id","source","transaction_id","status","discrepancies","reference_date",'
    b'"previous_result_id"\r\n'
)
EVENTS_HEADER = (
    b'"event_id","event_type","entity_type","entity_id","previous_state","new_state",'
    b'"reason","author","occurred_at","correlation_id","previous_hash","hash"\r\n'
)
UNREADABLE_DETAIL = "a stored record could not be read as a valid record; nothing was changed"
ROW_ID = UUID(int=9, version=4)
ROW_ID_TEXT = "00000000-0000-4000-8000-000000000009"


@pytest.fixture
def uow() -> FakeUnitOfWork:
    return FakeUnitOfWork()


@pytest.fixture
def client(uow: FakeUnitOfWork) -> Iterator[TestClient]:
    # The session factory is never used: the unit of work is overridden by the fake.
    application = create_app(sessionmaker())
    application.dependency_overrides[get_unit_of_work] = lambda: uow
    with TestClient(application, raise_server_exceptions=False) as test_client:
        yield test_client


def _store_results(uow: FakeUnitOfWork, *results: StoredReconciliationResult) -> None:
    with uow:
        for result in results:
            uow.reconciliation_results.add(result)
        uow.commit()


def _store_events(uow: FakeUnitOfWork, *events: AuditEvent) -> None:
    with uow:
        for event in events:
            uow.audit_events.add(event)
        uow.commit()


def _rows(raw: bytes) -> list[dict[str, str]]:
    """The data rows of an export, as dicts, read as a client would."""
    assert raw.startswith(BOM)
    return list(csv.DictReader(io.StringIO(raw[len(BOM) :].decode("utf-8"), newline="")))


def _json_as_cells(item: dict[str, Any]) -> dict[str, str]:
    """A JSON item written as CSV cells by the rules of ADR-0020 (without RN-43 prefixes)."""
    return {
        name: "" if value is None else "|".join(value) if isinstance(value, list) else str(value)
        for name, value in item.items()
    }


# ================================================================ headers and format


@pytest.mark.parametrize(
    ("path", "filename", "header"),
    [
        pytest.param(RESULTS, "reconciliation-results.csv", RESULTS_HEADER, id="results"),
        pytest.param(EVENTS, "audit-events.csv", EVENTS_HEADER, id="events"),
    ],
)
def test_rn43_empty_export_is_a_200_csv_attachment_with_only_the_header(
    client: TestClient, path: str, filename: str, header: bytes
) -> None:
    # Act
    response = client.get(path)
    # Assert
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == f'attachment; filename="{filename}"'
    assert response.headers["content-length"] == str(len(BOM + header))
    assert response.content == BOM + header
    assert "x-correlation-id" in response.headers


# ================================================================ reconciliation results


def test_rn16_rn30_rn43_results_export_has_the_current_result_of_each_key_in_key_order(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: TX-2 stored before TX-1; TX-1 has a first result replaced by a second one
    tx2 = make_stored_result(
        result_id=UUID(int=1, version=4),
        key=MatchKey("ACQUIRER_A", "TX-2"),
        status=ReconciliationStatus.PENDENTE,
        discrepancies=(),
    )
    tx1_old = make_stored_result(result_id=UUID(int=2, version=4))
    tx1_new = make_stored_result(
        result_id=UUID(int=3, version=4),
        status=ReconciliationStatus.CONCILIADO,
        discrepancies=(),
        previous_result_id=UUID(int=2, version=4),
    )
    _store_results(uow, tx2, tx1_old, tx1_new)
    # Act
    response = client.get(RESULTS)
    # Assert: only the current ones (3 for TX-1, then 1 for TX-2), key order
    assert response.content == BOM + RESULTS_HEADER + (
        b'"00000000-0000-4000-8000-000000000003","ACQUIRER_A","TX-1","CONCILIADO","",'
        b'"2026-03-20","00000000-0000-4000-8000-000000000002"\r\n'
        b'"00000000-0000-4000-8000-000000000001","ACQUIRER_A","TX-2","PENDENTE","",'
        b'"2026-03-20",""\r\n'
    )


def test_rn43_results_export_has_the_same_rows_and_values_as_the_json_listing(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    _store_results(
        uow,
        make_stored_result(result_id=UUID(int=1, version=4)),
        make_stored_result(
            result_id=UUID(int=2, version=4), key=MatchKey("ACQUIRER_B", "TX-9"), discrepancies=()
        ),
    )
    # Act
    exported = _rows(client.get(RESULTS).content)
    listed = client.get("/reconciliation-results").json()
    # Assert
    assert exported == [_json_as_cells(item) for item in listed]


def test_rn43_malicious_texts_of_a_result_are_exported_protected(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    _store_results(uow, make_stored_result(key=MatchKey("@SUM(1+1)", "-10.00"), discrepancies=()))
    # Act
    (row,) = _rows(client.get(RESULTS).content)
    # Assert
    assert (row["source"], row["transaction_id"]) == ("'@SUM(1+1)", "'-10.00")


# ================================================================ audit events


def test_rn33_rn43_audit_export_has_every_event_in_insertion_order(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: insertion order differs from the id order
    _store_events(
        uow,
        make_audit_event(event_id=UUID(int=7, version=4), hash="cd" * 32),
        make_audit_event(event_id=UUID(int=3, version=4), previous_hash="cd" * 32),
    )
    # Act
    rows = _rows(client.get(EVENTS).content)
    # Assert
    assert [row["event_id"] for row in rows] == [
        "00000000-0000-4000-8000-000000000007",
        "00000000-0000-4000-8000-000000000003",
    ]


def test_rn43_audit_export_has_the_same_rows_and_values_as_the_json_listing(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: an automatic event (nulls) and a manual one
    _store_events(
        uow,
        make_audit_event(event_id=UUID(int=1, version=4), previous_state=None),
        make_audit_event(
            event_id=UUID(int=2, version=4),
            event_type=AuditEventType.ESTORNO,
            previous_state=ReconciliationStatus.CONCILIADO,
            new_state=ReconciliationStatus.PENDENTE,
            reason="estorno pedido pela origem",
            author="ana.souza",
            previous_hash="ab" * 32,
            hash="ef" * 32,
        ),
    )
    # Act
    exported = _rows(client.get(EVENTS).content)
    listed = client.get("/audit-events").json()
    # Assert
    assert exported == [_json_as_cells(item) for item in listed]


def test_rn43_malicious_reason_and_author_are_exported_protected(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    _store_events(
        uow,
        make_audit_event(
            event_type=AuditEventType.AJUSTE,
            previous_state=ReconciliationStatus.DIVERGENTE,
            reason='=HYPERLINK("http://evil.example","clique")',
            author="@SUM(1+1)",
        ),
    )
    # Act
    response = client.get(EVENTS)
    (row,) = _rows(response.content)
    # Assert
    assert (row["reason"], row["author"]) == (
        '\'=HYPERLINK("http://evil.example","clique")',
        "'@SUM(1+1)",
    )
    assert b'"\'=HYPERLINK(""http://evil.example"",""clique"")"' in response.content


# ================================================================ errors


@pytest.mark.parametrize("path", [RESULTS, EVENTS])
def test_rn41_rn42_export_takes_no_query_parameters(client: TestClient, path: str) -> None:
    # Act
    response = client.get(path, params={"status": "CONCILIADO"})
    # Assert
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert (
        response.json()["detail"] == "invalid request: query.status: Extra inputs are not permitted"
    )


def _unreadable(record_type: StoredRecordType) -> Any:
    def read(*_args: object) -> NoReturn:
        raise UnreadableStoredRecordError(record_type, ROW_ID)

    return read


@pytest.mark.parametrize(
    ("path", "repository", "record_type"),
    [
        pytest.param(
            RESULTS, InMemoryReconciliationResultRepository, "reconciliation_result", id="results"
        ),
        pytest.param(EVENTS, InMemoryAuditEventRepository, "audit_event", id="events"),
    ],
)
def test_rn42_unreadable_stored_row_answers_the_own_500_and_no_csv(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    repository: type,
    record_type: StoredRecordType,
) -> None:
    # Arrange
    monkeypatch.setattr(repository, "list_all", _unreadable(record_type))
    # Act
    with structlog.testing.capture_logs() as logs:
        response = client.get(path)
    # Assert: RFC 9457 with the fixed text of ADR-0019; nothing of the row, no attachment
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
    assert ROW_ID_TEXT not in response.text
    (log,) = [entry for entry in logs if entry["event"] == "unreadable_stored_record"]
    assert (log["record_type"], log["record_id"]) == (record_type, ROW_ID_TEXT)
    assert [entry for entry in logs if entry["event"] == "unhandled_error"] == []


# ================================================================ Idempotency-Key and OpenAPI


@pytest.mark.parametrize("path", [RESULTS, EVENTS])
def test_rn22_rn43_idempotency_key_is_ignored_by_the_exports(
    client: TestClient, uow: FakeUnitOfWork, path: str
) -> None:
    # Arrange: one row in each export
    _store_results(uow, make_stored_result())
    _store_events(uow, make_audit_event())
    without_key = client.get(path)
    # Act
    with_key = client.get(path, headers={"Idempotency-Key": "export-key-1"})
    # Assert: the same 200 and the same bytes; the key is neither validated nor stored
    assert (with_key.status_code, without_key.status_code) == (200, 200)
    assert with_key.content == without_key.content
    assert with_key.headers["content-type"] == "text/csv; charset=utf-8"


PROBLEM_CONTENT = {
    "application/problem+json": {},
    "application/json": {"schema": {"$ref": "#/components/schemas/ProblemDetails"}},
}


@pytest.mark.parametrize("path", [RESULTS, EVENTS])
def test_rn42_rn43_openapi_documents_the_csv_200_and_the_problem_details_errors(
    client: TestClient, path: str
) -> None:
    # Act
    spec = client.get("/openapi.json").json()
    # Assert
    responses = spec["paths"][path]["get"]["responses"]
    assert set(responses) == {"200", "422", "500"}
    assert responses["200"]["content"] == {"text/csv": {"schema": {"type": "string"}}}
    assert responses["422"]["content"] == PROBLEM_CONTENT
    assert responses["500"]["content"] == PROBLEM_CONTENT
    assert "ProblemDetails" in spec["components"]["schemas"]
