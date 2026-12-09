"""Route tests of ``GET /health/live`` and ``GET /health/ready`` with fakes (RN-41, RN-42;
ADR-0021).

Liveness answers 200 without touching the database nor the unit of work. Readiness asks the
`DatabaseProbe` port: 200 when it answers, 503 RFC 9457 with a fixed text when it raises
`DatabaseUnavailableError`, logged with the error types only. Both refuse query parameters
(422), read no body and ignore the ``Idempotency-Key``.
"""

from collections.abc import Iterator
from typing import Any, NoReturn

import pytest
import structlog
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from conciliacao.api.app import create_app
from conciliacao.api.dependencies import get_database_probe, get_unit_of_work
from conciliacao.application.ports import DatabaseUnavailableError

PROBLEM_KEYS = {"type", "title", "status", "detail", "instance"}
READY_DETAIL = "the database is not available"
CAUSE_TYPE = "sqlalchemy.exc.OperationalError"


class FakeProbe:
    """`DatabaseProbe` that counts its calls and answers or fails as configured."""

    def __init__(self, error: Exception | None = None) -> None:
        self.calls = 0
        self._error = error

    def ping(self) -> None:
        self.calls += 1
        if self._error is not None:
            raise self._error


def _no_unit_of_work() -> NoReturn:
    raise AssertionError("health checks must not open a unit of work")


def _client(probe: FakeProbe) -> TestClient:
    # The session factory is never used: the probe and the unit of work are overridden.
    application = create_app(sessionmaker())
    application.dependency_overrides[get_database_probe] = lambda: probe
    application.dependency_overrides[get_unit_of_work] = _no_unit_of_work
    return TestClient(application, raise_server_exceptions=False)


@pytest.fixture
def probe() -> FakeProbe:
    return FakeProbe()


@pytest.fixture
def client(probe: FakeProbe) -> Iterator[TestClient]:
    with _client(probe) as test_client:
        yield test_client


@pytest.fixture
def failing_client() -> Iterator[TestClient]:
    with _client(FakeProbe(DatabaseUnavailableError(CAUSE_TYPE))) as test_client:
        yield test_client


# ================================================================ liveness


def test_live_answers_200_without_touching_the_database(
    client: TestClient, probe: FakeProbe
) -> None:
    # Act
    response = client.get("/health/live")
    # Assert
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {"status": "ok"}
    assert probe.calls == 0
    assert "x-correlation-id" in response.headers


def test_live_answers_200_even_when_the_database_is_down(failing_client: TestClient) -> None:
    # Act
    response = failing_client.get("/health/live")
    # Assert
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


# ================================================================ readiness


def test_ready_answers_200_when_the_database_answers(client: TestClient, probe: FakeProbe) -> None:
    # Act
    response = client.get("/health/ready")
    # Assert
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {"status": "ok"}
    assert probe.calls == 1


def test_rn42_ready_answers_503_problem_details_with_a_fixed_text(
    failing_client: TestClient,
) -> None:
    # Act
    response = failing_client.get("/health/ready")
    # Assert
    assert response.status_code == 503
    assert response.headers["content-type"] == "application/problem+json"
    correlation_id = response.headers["x-correlation-id"]
    assert response.json() == {
        "type": "about:blank",
        "title": "Service Unavailable",
        "status": 503,
        "detail": READY_DETAIL,
        "instance": f"urn:uuid:{correlation_id}",
    }
    assert response.json().keys() == PROBLEM_KEYS
    assert CAUSE_TYPE not in response.text


def test_rn42_ready_logs_only_the_error_types(failing_client: TestClient) -> None:
    # Act
    with structlog.testing.capture_logs() as logs:
        response = failing_client.get("/health/ready")
    # Assert: one warning with the types; not an unhandled error
    (log,) = [entry for entry in logs if entry["event"] == "database_unavailable"]
    assert log == {
        "event": "database_unavailable",
        "log_level": "warning",
        "correlation_id": response.headers["x-correlation-id"],
        "status_code": 503,
        "error_type": "DatabaseUnavailableError",
        "cause_type": CAUSE_TYPE,
    }
    assert [entry for entry in logs if entry["event"] == "unhandled_error"] == []


def test_rn42_unexpected_probe_error_is_the_generic_500() -> None:
    # Arrange: only DatabaseUnavailableError means "not ready"; any other error is a bug
    with _client(FakeProbe(LookupError("internal detail 9Z"))) as client:
        # Act
        response = client.get("/health/ready")
    # Assert
    assert response.status_code == 500
    assert response.json()["detail"] == "an unexpected error occurred"
    assert "internal detail 9Z" not in response.text


def test_database_unavailable_error_message_is_fixed() -> None:
    # Act
    error = DatabaseUnavailableError(CAUSE_TYPE)
    # Assert
    assert str(error) == "the database did not answer"
    assert error.cause_type == CAUSE_TYPE


# ================================================================ common to both


@pytest.mark.parametrize("path", ["/health/live", "/health/ready"])
def test_rn41_health_checks_take_no_query_parameters(
    client: TestClient, probe: FakeProbe, path: str
) -> None:
    # Act
    response = client.get(path, params={"verbose": "1"})
    # Assert: the name is reported, never the value; the probe is not asked
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert (
        response.json()["detail"]
        == "invalid request: query.verbose: Extra inputs are not permitted"
    )
    assert probe.calls == 0


@pytest.mark.parametrize("path", ["/health/live", "/health/ready"])
def test_rn22_health_checks_ignore_the_idempotency_key(client: TestClient, path: str) -> None:
    # Arrange: even a key out of the format (which would be a 422 where the key is read)
    headers = {"Idempotency-Key": "not a valid key"}
    # Act
    response = client.get(path, headers=headers)
    # Assert
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("path", ["/health/live", "/health/ready"])
def test_health_checks_answer_only_get(client: TestClient, path: str) -> None:
    # Act
    response = client.post(path, content=b"{}", headers={"Content-Type": "application/json"})
    # Assert
    assert response.status_code == 405


@pytest.mark.parametrize("path", ["/health/live", "/health/ready"])
def test_health_checks_ignore_a_request_body(client: TestClient, path: str) -> None:
    # Act
    response = client.request(
        "GET", path, content=b"x" * 100_000, headers={"Content-Type": "text/plain"}
    )
    # Assert: no body is read, so neither 413 nor 415
    assert response.status_code == 200


def test_openapi_documents_the_health_checks(client: TestClient) -> None:
    # Act
    paths: dict[str, Any] = client.get("/openapi.json").json()["paths"]
    # Assert
    assert set(paths["/health/live"]) == {"get"}
    assert set(paths["/health/ready"]) == {"get"}
    ready = paths["/health/ready"]["get"]["responses"]
    assert set(ready) == {"200", "422", "503"}
    assert "application/problem+json" in ready["503"]["content"]
