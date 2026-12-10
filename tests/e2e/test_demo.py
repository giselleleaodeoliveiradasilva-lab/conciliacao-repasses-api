"""``examples/demo.py`` end to end against the real API on PostgreSQL 17 (D9, ADR-0022).

The demo is the smoke test of the CI (against the Docker Compose stack). Here the same flow
runs against `create_app` on the testcontainers database, through a transport that sends the
requests to a ``TestClient`` instead of the network: health, contracts with
``Idempotency-Key``, the CSV batches of ``examples/``, the reconciliation, the listing, the
manual adjustment, the audit chain and both CSV exports, with every expected status checked by
the demo itself. The real clock and identifier generator are used, as in the stack. The
`engine` fixture truncates every table at the end.

This is not a second copy of the API suite: the behaviors are fixed by the other e2e tests;
this one only proves that the demo and its data agree with the API.
"""

import io
from collections.abc import Iterator, Mapping

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.api.app import create_app
from examples.demo import DemoError, HttpResponse, Transport, run_demo

pytestmark = pytest.mark.e2e


@pytest.fixture
def client(session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    with TestClient(create_app(session_factory)) as test_client:
        yield test_client


def _transport(client: TestClient) -> Transport:
    def send(
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse:
        response = client.request(method, path, content=body, headers=dict(headers or {}))
        return HttpResponse(
            status=response.status_code,
            headers={name.lower(): value for name, value in response.headers.items()},
            body=response.content,
        )

    return send


def test_demo_runs_the_whole_flow_and_every_check_passes(client: TestClient) -> None:
    # Arrange
    out = io.StringIO()
    # Act
    run_demo(_transport(client), out)
    # Assert: the summary lists the keys of every status; the adjusted one became CONCILIADO
    summary = out.getvalue()
    assert "adquirente-alfa  ALFA-002  CONCILIADO" in summary
    assert "adquirente-alfa  ALFA-004  DUPLICADO   DUPLICIDADE" in summary
    assert "gateway-beta     BETA-003  DIVERGENTE  VALOR, PRAZO" in summary
    assert "gateway-beta     BETA-002  PENDENTE" in summary
    assert "cadeia de auditoria íntegra" in summary
    assert "Demo concluído: todas as verificações passaram." in summary


def test_demo_refuses_a_database_that_already_has_its_data(client: TestClient) -> None:
    # Arrange: a first run leaves the contracts of the demo sources
    run_demo(_transport(client), io.StringIO())
    out = io.StringIO()
    # Act / Assert: a second run would find adjusted keys; it stops before writing anything
    with pytest.raises(DemoError, match="banco vazio"):
        run_demo(_transport(client), out)
    assert len(client.get("/contracts").json()) == 2
