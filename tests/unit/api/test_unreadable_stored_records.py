"""Reads that meet a stored row that cannot be read as a valid record (RN-33, RN-42).

The fakes never hold unreadable rows (only the database does, see
`tests/integration/test_unreadable_stored_records.py` and `tests/e2e`), so the read of the
fake repository is made to raise `UnreadableStoredRecordError`, as the SQLAlchemy repository
does. The routes answer a 500 Problem Details with a fixed text of its own (not the generic
one), and the log has the kind and the id of the row, never its content (ADR-0019).
"""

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
from tests.fakes.repositories import (
    InMemoryAuditEventRepository,
    InMemoryReconciliationResultRepository,
)
from tests.fakes.unit_of_work import FakeUnitOfWork

PROBLEM_KEYS = {"type", "title", "status", "detail", "instance"}
DETAIL = "a stored record could not be read as a valid record; nothing was changed"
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


def _unreadable(record_type: StoredRecordType) -> Any:
    def read(*_args: object) -> NoReturn:
        raise UnreadableStoredRecordError(record_type, ROW_ID)

    return read


@pytest.mark.parametrize(
    ("path", "repository", "method", "record_type"),
    [
        pytest.param(
            "/audit-events",
            InMemoryAuditEventRepository,
            "list_all",
            "audit_event",
            id="audit-events",
        ),
        pytest.param(
            "/reconciliation-results",
            InMemoryReconciliationResultRepository,
            "list_all",
            "reconciliation_result",
            id="reconciliation-results",
        ),
        pytest.param(
            f"/reconciliation-results/{ROW_ID_TEXT}",
            InMemoryReconciliationResultRepository,
            "find_by_id",
            "reconciliation_result",
            id="reconciliation-result-by-id",
        ),
    ],
)
def test_rn42_unreadable_stored_row_answers_500_with_a_fixed_text_of_its_own(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    repository: type,
    method: str,
    record_type: StoredRecordType,
) -> None:
    # Arrange
    monkeypatch.setattr(repository, method, _unreadable(record_type))
    # Act
    with structlog.testing.capture_logs() as logs:
        response = client.get(path)
    # Assert: RFC 9457 with the fixed text; nothing of the row (not even its id)
    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    correlation_id = response.headers["x-correlation-id"]
    assert response.json() == {
        "type": "about:blank",
        "title": "Internal Server Error",
        "status": 500,
        "detail": DETAIL,
        "instance": f"urn:uuid:{correlation_id}",
    }
    assert response.json().keys() == PROBLEM_KEYS
    assert ROW_ID_TEXT not in response.text
    # Assert: logged once as an error with kind and id only; not as an unhandled error
    (log,) = [entry for entry in logs if entry["event"] == "unreadable_stored_record"]
    assert log == {
        "event": "unreadable_stored_record",
        "log_level": "error",
        "correlation_id": correlation_id,
        "status_code": 500,
        "error_type": "UnreadableStoredRecordError",
        "record_type": record_type,
        "record_id": ROW_ID_TEXT,
    }
    assert [entry for entry in logs if entry["event"] == "unhandled_error"] == []


def test_rn33_verification_is_not_affected_by_the_listing_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange: only the listing read fails; the verification has its own read
    monkeypatch.setattr(InMemoryAuditEventRepository, "list_all", _unreadable("audit_event"))
    # Act
    response = client.get("/audit-events/verification")
    # Assert
    assert response.status_code == 200
    assert response.json() == {"intact": True, "event_id": None, "position": None, "issue": None}


def test_rn42_error_message_names_only_the_kind_and_the_id() -> None:
    # Act
    error = UnreadableStoredRecordError("audit_event", ROW_ID)
    # Assert
    assert (error.record_type, error.record_id) == ("audit_event", ROW_ID)
    assert str(error) == f"stored audit_event {ROW_ID_TEXT} cannot be read as a valid record"
