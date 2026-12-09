"""``GET /health/live`` and ``GET /health/ready`` end to end on a real PostgreSQL 17 (RN-42;
ADR-0021).

HTTP -> `create_app` -> `SqlAlchemyDatabaseProbe` -> ``SELECT 1``. Readiness answers 200 on
the migrated test database and 503 when the database refuses the connection (here, a wrong
password), without echoing the error, the URL nor the password. Same Docker policy as
`tests/integration` (shared fixtures in `tests.postgres_fixtures`).
"""

from collections.abc import Iterator

import pytest
import structlog
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.api.app import create_app
from conciliacao.infrastructure.db.session import create_database_engine, create_session_factory

pytestmark = pytest.mark.e2e

WRONG_PASSWORD = "wr0ng-Pa55-7Q"  # noqa: S105 - fictitious, only checked for absence


@pytest.fixture
def client(session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    with TestClient(create_app(session_factory)) as test_client:
        yield test_client


@pytest.fixture
def refused_client(database_url: str) -> Iterator[TestClient]:
    """App on the test database, but with a password the database refuses."""
    url = make_url(database_url).set(password=WRONG_PASSWORD)
    engine = create_database_engine(url.render_as_string(hide_password=False))
    try:
        app = create_app(create_session_factory(engine))
        with TestClient(app, raise_server_exceptions=False) as test_client:
            yield test_client
    finally:
        engine.dispose()


def test_live_answers_200(client: TestClient) -> None:
    # Act
    response = client.get("/health/live")
    # Assert
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_answers_200_on_the_migrated_database(client: TestClient) -> None:
    # Act
    response = client.get("/health/ready")
    # Assert
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_rn42_ready_answers_503_when_the_database_refuses_the_connection(
    refused_client: TestClient,
) -> None:
    # Act
    with structlog.testing.capture_logs() as logs:
        response = refused_client.get("/health/ready")
    # Assert: fixed text, nothing of the database error, the URL nor the password
    assert response.status_code == 503
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == "the database is not available"
    assert WRONG_PASSWORD not in response.text
    assert "password" not in response.text.lower()
    (log,) = [entry for entry in logs if entry["event"] == "database_unavailable"]
    assert log["cause_type"] == "sqlalchemy.exc.OperationalError"
    assert WRONG_PASSWORD not in repr(logs)


def test_live_answers_200_when_the_database_refuses_the_connection(
    refused_client: TestClient,
) -> None:
    # Act
    response = refused_client.get("/health/live")
    # Assert: liveness never touches the database
    assert response.status_code == 200
