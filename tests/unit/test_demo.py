"""Unit tests of the verification logic of ``examples/demo.py`` (D9, ADR-0022).

The demo runs only with the standard library against a running API and ends with a non-zero
code when the API answers something other than the expected; it is the smoke test of the CI.
Its whole flow against the real API (PostgreSQL included) is in ``tests/e2e/test_demo.py``;
here are the parts that do not need the API: the base URL, the comparison of the results with
the expected ones, the reading of a CSV export, the HTTP transport (against a local server on
the loopback) and the exit code of ``main``.

``examples/`` is outside the measured package (``[tool.coverage.run] source``), so these tests
do not change the coverage of ``conciliacao``.
"""

import io
import json
import threading
from collections.abc import Iterator, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from examples.demo import (
    ACQUIRER,
    BASE_URL_ENV,
    DEFAULT_BASE_URL,
    EXPECTED_RESULTS,
    GATEWAY,
    DemoError,
    ExpectedResult,
    HttpResponse,
    Transport,
    UrllibTransport,
    compare_results,
    main,
    read_csv_export,
    resolve_base_url,
)

BOM = "\ufeff"


def _result(
    source: str, transaction_id: str, status: str, discrepancies: list[str]
) -> dict[str, object]:
    return {
        "result_id": "00000000-0000-4000-8000-000000000001",
        "source": source,
        "transaction_id": transaction_id,
        "status": status,
        "discrepancies": discrepancies,
        "reference_date": "2026-03-20",
        "previous_result_id": None,
    }


EXPECTED = {
    (ACQUIRER, "ALFA-001"): ExpectedResult("CONCILIADO", ()),
    (GATEWAY, "BETA-003"): ExpectedResult("DIVERGENTE", ("VALOR", "PRAZO")),
}


# ---------------------------------------------------------------- expected scenarios


def test_expected_results_cover_every_status_and_both_kinds_of_divergence() -> None:
    # Assert: the scenarios the demo promises (D9)
    statuses = {expected.status for expected in EXPECTED_RESULTS.values()}
    discrepancies = {kind for e in EXPECTED_RESULTS.values() for kind in e.discrepancies}
    assert statuses == {"CONCILIADO", "DIVERGENTE", "PENDENTE", "DUPLICADO"}
    assert {"VALOR", "PRAZO", "DUPLICIDADE"} <= discrepancies
    assert {source for source, _ in EXPECTED_RESULTS} == {"adquirente-alfa", "gateway-beta"}


# ---------------------------------------------------------------- base URL


def test_base_url_defaults_to_localhost_8000() -> None:
    # Act / Assert
    assert resolve_base_url(None, {}) == DEFAULT_BASE_URL == "http://127.0.0.1:8000"


def test_base_url_comes_from_the_environment_when_there_is_no_argument() -> None:
    # Act / Assert
    assert resolve_base_url(None, {BASE_URL_ENV: "http://api:8000/"}) == "http://api:8000"


def test_base_url_argument_wins_over_the_environment() -> None:
    # Act / Assert
    environ = {BASE_URL_ENV: "http://api:8000"}
    assert resolve_base_url("https://example.test/prefix", environ) == (
        "https://example.test/prefix"
    )


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("ftp://127.0.0.1:8000", id="other-scheme"),
        pytest.param("file:///etc/passwd", id="file-scheme"),
        pytest.param("127.0.0.1:8000", id="no-scheme"),
        pytest.param("http://", id="no-host"),
        pytest.param("http://user:secret@127.0.0.1:8000", id="credentials"),
        pytest.param("http://127.0.0.1:8000/?x=1", id="query"),
        pytest.param("http://127.0.0.1:8000/#x", id="fragment"),
    ],
)
def test_base_url_is_refused_without_echoing_it(url: str) -> None:
    # Act / Assert: the message never repeats the URL (it could carry a secret)
    with pytest.raises(DemoError, match="base URL") as raised:
        resolve_base_url(url, {})
    assert url not in str(raised.value)
    assert "secret" not in str(raised.value)


# ---------------------------------------------------------------- comparison


def test_matching_results_have_no_problem() -> None:
    # Arrange
    results = [
        _result(ACQUIRER, "ALFA-001", "CONCILIADO", []),
        _result(GATEWAY, "BETA-003", "DIVERGENTE", ["VALOR", "PRAZO"]),
    ]
    # Act / Assert
    assert compare_results(EXPECTED, results) == []


def test_results_of_other_sources_are_ignored() -> None:
    # Arrange: data of another source in the same database does not disturb the demo
    results = [
        _result(ACQUIRER, "ALFA-001", "CONCILIADO", []),
        _result("outra-origem", "X-1", "DUPLICADO", ["DUPLICIDADE"]),
        _result(GATEWAY, "BETA-003", "DIVERGENTE", ["VALOR", "PRAZO"]),
    ]
    # Act / Assert
    assert compare_results(EXPECTED, results) == []


def test_a_different_status_is_a_problem() -> None:
    # Arrange
    results = [
        _result(ACQUIRER, "ALFA-001", "PENDENTE", []),
        _result(GATEWAY, "BETA-003", "DIVERGENTE", ["VALOR", "PRAZO"]),
    ]
    # Act / Assert
    assert compare_results(EXPECTED, results) == [
        "adquirente-alfa/ALFA-001: esperado CONCILIADO [], obtido PENDENTE []"
    ]


def test_different_discrepancies_are_a_problem() -> None:
    # Arrange: only VALOR, PRAZO missing
    results = [
        _result(ACQUIRER, "ALFA-001", "CONCILIADO", []),
        _result(GATEWAY, "BETA-003", "DIVERGENTE", ["VALOR"]),
    ]
    # Act / Assert
    assert compare_results(EXPECTED, results) == [
        "gateway-beta/BETA-003: esperado DIVERGENTE [VALOR, PRAZO], obtido DIVERGENTE [VALOR]"
    ]


def test_a_missing_key_and_an_unexpected_key_are_problems() -> None:
    # Arrange
    results = [
        _result(ACQUIRER, "ALFA-001", "CONCILIADO", []),
        _result(ACQUIRER, "ALFA-999", "PENDENTE", []),
    ]
    # Act / Assert
    assert compare_results(EXPECTED, results) == [
        "gateway-beta/BETA-003: ausente",
        "adquirente-alfa/ALFA-999: inesperado (PENDENTE)",
    ]


def test_a_repeated_key_is_a_problem() -> None:
    # Arrange: the listing has one current result per key
    results = [
        _result(ACQUIRER, "ALFA-001", "CONCILIADO", []),
        _result(ACQUIRER, "ALFA-001", "CONCILIADO", []),
        _result(GATEWAY, "BETA-003", "DIVERGENTE", ["VALOR", "PRAZO"]),
    ]
    # Act / Assert
    assert compare_results(EXPECTED, results) == ["adquirente-alfa/ALFA-001: repetido"]


# ---------------------------------------------------------------- CSV export


def _csv_response(body: bytes, content_type: str = "text/csv; charset=utf-8") -> HttpResponse:
    return HttpResponse(status=200, headers={"content-type": content_type}, body=body)


def test_csv_export_is_read_as_rows_without_the_bom() -> None:
    # Arrange
    body = f'{BOM}"source","status"\r\n"gateway-beta","PENDENTE"\r\n'.encode()
    # Act
    rows = read_csv_export(_csv_response(body))
    # Assert
    assert rows == [{"source": "gateway-beta", "status": "PENDENTE"}]


def test_csv_export_with_only_the_header_has_no_rows() -> None:
    # Act / Assert
    assert read_csv_export(_csv_response(f'{BOM}"a","b"\r\n'.encode())) == []


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        pytest.param(b'"a"\r\n"1"\r\n', "text/csv; charset=utf-8", id="no-bom"),
        pytest.param(f'{BOM}"a"\r\n'.encode(), "application/json", id="not-csv"),
        pytest.param(b"", "text/csv; charset=utf-8", id="empty"),
    ],
)
def test_csv_export_out_of_the_format_is_refused(body: bytes, content_type: str) -> None:
    # Act / Assert
    with pytest.raises(DemoError, match="CSV"):
        read_csv_export(_csv_response(body, content_type))


# ---------------------------------------------------------------- HTTP transport (loopback)


class _Handler(BaseHTTPRequestHandler):
    """Answers ``/ok`` with 200 and an echo of the request; anything else with 404."""

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        payload = {
            "path": self.path,
            "body": self.rfile.read(length).decode(),
            "key": self.headers.get("Idempotency-Key"),
        }
        status = 200 if self.path.startswith("/ok") else 404
        encoded = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, format: str, *args: object) -> None:
        del format, args  # keep the test output clean


@pytest.fixture
def server_url() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_transport_sends_method_path_body_and_headers(server_url: str) -> None:
    # Arrange
    transport = UrllibTransport(server_url + "/")
    # Act
    response = transport("POST", "/ok?x=1", body=b"abc", headers={"Idempotency-Key": "k-1"})
    # Assert
    assert response.status == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {"path": "/ok?x=1", "body": "abc", "key": "k-1"}


def test_transport_returns_an_error_status_instead_of_raising(server_url: str) -> None:
    # Act
    response = UrllibTransport(server_url)("POST", "/missing", body=b"")
    # Assert
    assert response.status == 404
    assert response.json()["path"] == "/missing"


def test_transport_reports_an_unreachable_api_without_the_cause() -> None:
    # Arrange: nothing listens on the discard port of the loopback
    transport = UrllibTransport("http://127.0.0.1:9", timeout=2.0)
    # Act / Assert
    with pytest.raises(DemoError, match="API inacessível"):
        transport("GET", "/health/live")


# ---------------------------------------------------------------- main


class _ScriptedTransport:
    """Answers every request with the same response and records the paths."""

    def __init__(self, response: HttpResponse) -> None:
        self.paths: list[str] = []
        self._response = response

    def __call__(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse:
        del method, body, headers
        self.paths.append(path)
        return self._response


def test_main_ends_with_code_1_at_the_first_unexpected_answer() -> None:
    # Arrange: every route answers 503
    transport = _ScriptedTransport(HttpResponse(status=503, headers={}, body=b"{}"))
    out = io.StringIO()
    # Act
    code = main([], environ={}, out=out, transport_factory=lambda _url: transport)
    # Assert
    assert code == 1
    assert transport.paths == ["/health/live"]
    assert "FALHOU" in out.getvalue()
    assert "GET /health/live: esperado 200, obtido 503" in out.getvalue()


def test_main_ends_with_code_1_for_an_invalid_base_url_without_calling_the_api() -> None:
    # Arrange
    out = io.StringIO()
    called: list[str] = []

    def factory(url: str) -> Transport:
        called.append(url)
        return _ScriptedTransport(HttpResponse(status=200, headers={}, body=b""))

    # Act
    code = main(["--base-url", "ftp://x"], environ={}, out=out, transport_factory=factory)
    # Assert
    assert code == 1
    assert called == []
    assert "FALHOU" in out.getvalue()
