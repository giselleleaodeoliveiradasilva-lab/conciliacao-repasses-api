"""The readiness check gives up after the 5 s ``connect_timeout`` (ADR-0021).

A database that never answers is simulated by a local TCP socket that accepts the connection
(the kernel completes the handshake through the backlog) and never sends a byte, so psycopg
waits for the server's reply until ``connect_timeout``. This is deterministic and needs no
Docker; an address that drops packets (e.g. 10.255.255.1) is not used because, depending on
the network, it is refused at once instead of dropped.
"""

import socket
import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from conciliacao.api.app import create_app
from conciliacao.infrastructure.db.session import create_database_engine, create_session_factory

pytestmark = pytest.mark.integration


@pytest.fixture
def silent_port() -> Iterator[int]:
    """Port of a local server that accepts TCP connections and never answers."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(8)
        yield server.getsockname()[1]


def test_ready_answers_503_after_about_5_seconds_when_the_database_never_answers(
    silent_port: int,
) -> None:
    # Arrange
    engine = create_database_engine(f"postgresql+psycopg://user:pw@127.0.0.1:{silent_port}/db")
    app = create_app(create_session_factory(engine))
    # Act
    with TestClient(app, raise_server_exceptions=False) as client:
        started = time.monotonic()
        response = client.get("/health/ready")
        elapsed = time.monotonic() - started
    engine.dispose()
    # Assert: the 5 s timeout, not the OS one (minutes); margin for a loaded machine
    assert response.status_code == 503
    assert 4.5 <= elapsed < 15
