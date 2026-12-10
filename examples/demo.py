"""End-to-end demo of the reconciliation API, using only the standard library (ADR-0022).

Runs against an API that is already running (``docker compose up``, or ``uv run uvicorn``)::

    python examples/demo.py                                  # http://127.0.0.1:8000
    python examples/demo.py --base-url http://127.0.0.1:8000
    CONCILIACAO_API_URL=http://127.0.0.1:8000 python examples/demo.py

It walks the whole flow with the fictitious sources ``adquirente-alfa`` and ``gateway-beta``
and the files of this directory: health checks, contracts with ``Idempotency-Key`` (RN-22),
the CSV batches (RN-20, RN-41), the reconciliation at 2026-03-20, the listing of the current
results, a manual adjustment (RN-30, RN-31), the audit chain (RN-33) and both CSV exports
(RN-43). Every answer is checked against the expected one; the first difference stops the
demo with exit code 1, so it is also the smoke test of the CI. It stops before writing
anything if the database already has a contract or a result of the two demo sources
(``docker compose down -v`` gives an empty database). No secret is printed: the API has
none, and a base URL with credentials is refused.

Expected results (contract of ``adquirente-alfa``: 1.99% + 0.50, D+2, 1 day of tolerance,
exact amount; ``gateway-beta``: 2.5%, D+1, no day of tolerance, 0.01 of amount tolerance):

- ``ALFA-001`` CONCILIADO: fee 150.00 x 0.0199 = 2.985 -> 2.98 (ROUND_HALF_EVEN, RN-03), so
  the expected net is 146.52 (rounding half up would give 146.51).
- ``ALFA-002`` DIVERGENTE [VALOR]: 95.00 paid instead of 97.51; then adjusted to CONCILIADO.
- ``ALFA-003`` DIVERGENTE [PRAZO]: paid on 03-16, window 03-11 to 03-13.
- ``ALFA-004`` DUPLICADO [DUPLICIDADE]: two settlements of the same transaction (RN-14).
- ``ALFA-005`` PENDENTE: sale of 03-18, still inside its window (until 03-21).
- ``BETA-001`` CONCILIADO: 77.99 paid instead of 78.00, inside the 0.01 tolerance (RN-05).
- ``BETA-002`` PENDENTE: settlement without sale, inside its window (RN-13).
- ``BETA-003`` DIVERGENTE [VALOR, PRAZO]: every divergence is reported (RN-12).
"""

import argparse
import csv
import io
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, TextIO

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
BASE_URL_ENV = "CONCILIACAO_API_URL"
EXAMPLES_DIR = Path(__file__).resolve().parent

ACQUIRER = "adquirente-alfa"
GATEWAY = "gateway-beta"
DEMO_SOURCES = (ACQUIRER, GATEWAY)
REFERENCE_DATE = "2026-03-20"
AUTHOR = "analista-demo"
ADJUSTED_KEY = (ACQUIRER, "ALFA-002")

CONTRACT_FILES = ("contrato-adquirente-alfa.json", "contrato-gateway-beta.json")
BATCH_FILES = (
    (ACQUIRER, "ledger_entries", "adquirente-alfa-lancamentos.csv"),
    (ACQUIRER, "settlements", "adquirente-alfa-liquidacoes.csv"),
    (GATEWAY, "ledger_entries", "gateway-beta-lancamentos.csv"),
    (GATEWAY, "settlements", "gateway-beta-liquidacoes.csv"),
)

_JSON = "application/json"
_BOM = "\ufeff"


class DemoError(Exception):
    """The API answered something other than the expected, or could not be reached."""


@dataclass(frozen=True, slots=True)
class ExpectedResult:
    """Expected current status of a key and its discrepancies, in the API order."""

    status: str
    discrepancies: tuple[str, ...]


Key = tuple[str, str]

EXPECTED_RESULTS: Mapping[Key, ExpectedResult] = {
    (ACQUIRER, "ALFA-001"): ExpectedResult("CONCILIADO", ()),
    (ACQUIRER, "ALFA-002"): ExpectedResult("DIVERGENTE", ("VALOR",)),
    (ACQUIRER, "ALFA-003"): ExpectedResult("DIVERGENTE", ("PRAZO",)),
    (ACQUIRER, "ALFA-004"): ExpectedResult("DUPLICADO", ("DUPLICIDADE",)),
    (ACQUIRER, "ALFA-005"): ExpectedResult("PENDENTE", ()),
    (GATEWAY, "BETA-001"): ExpectedResult("CONCILIADO", ()),
    (GATEWAY, "BETA-002"): ExpectedResult("PENDENTE", ()),
    (GATEWAY, "BETA-003"): ExpectedResult("DIVERGENTE", ("VALOR", "PRAZO")),
}

EXPECTED_AFTER_ADJUSTMENT: Mapping[Key, ExpectedResult] = {
    **EXPECTED_RESULTS,
    ADJUSTED_KEY: ExpectedResult("CONCILIADO", ()),
}


# ---------------------------------------------------------------- HTTP


@dataclass(frozen=True, slots=True)
class HttpResponse:
    """Status, headers (names in lower case) and raw body of an answer."""

    status: int
    headers: Mapping[str, str]
    body: bytes

    def json(self) -> Any:  # JSON of the API: any shape, checked by the caller
        """Body decoded as JSON."""
        return json.loads(self.body)


class Transport(Protocol):
    """Sends one request to the API; ``path`` starts with ``/`` and may carry a query."""

    def __call__(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse: ...


def validate_base_url(url: str) -> str:
    """Return the base URL without the final ``/``; refuse anything but plain http(s).

    The message never repeats the URL: a URL with credentials would print a secret.

    Raises:
        DemoError: Other scheme, no host, credentials, query or fragment.
    """
    parts = urllib.parse.urlsplit(url.strip())
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
    ):
        raise DemoError(
            "invalid base URL: use http(s)://host[:port][/prefix], without credentials, "
            "query or fragment"
        )
    return urllib.parse.urlunsplit(parts).rstrip("/")


def resolve_base_url(argument: str | None, environ: Mapping[str, str]) -> str:
    """Base URL from the argument, else from ``CONCILIACAO_API_URL``, else the default."""
    return validate_base_url(argument or environ.get(BASE_URL_ENV) or DEFAULT_BASE_URL)


class UrllibTransport:
    """`Transport` over ``urllib`` (standard library); an error status is an answer."""

    def __init__(self, base_url: str, timeout: float = 30.0) -> None:
        self._base_url = validate_base_url(base_url)
        self._timeout = timeout

    def __call__(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse:
        request = urllib.request.Request(  # noqa: S310 - scheme checked by validate_base_url
            self._base_url + path, data=body, headers=dict(headers or {}), method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as answer:  # noqa: S310
                return _response(answer.status, answer.headers.items(), answer.read())
        except urllib.error.HTTPError as error:
            with error:
                return _response(error.code, error.headers.items(), error.read())
        except OSError as error:  # URLError, refused, reset, timeout
            raise DemoError(
                f"API inacessível em {self._base_url} ({type(error).__name__})"
            ) from None


def _response(status: int, headers: Iterable[tuple[str, str]], body: bytes) -> HttpResponse:
    return HttpResponse(status, {name.lower(): value for name, value in headers}, body)


# ---------------------------------------------------------------- checks


def compare_results(
    expected: Mapping[Key, ExpectedResult], results: Sequence[Mapping[str, Any]]
) -> list[str]:
    """Differences between the expected and the listed current results of the demo sources.

    Results of other sources are ignored. Returns one message per missing, repeated,
    unexpected or different key: missing keys first (in expected order), then the others in
    listing order. An empty list means everything matches.
    """
    listed: dict[Key, Mapping[str, Any]] = {}
    problems: list[str] = []
    for result in results:
        if result["source"] not in {source for source, _ in expected}:
            continue
        key = (str(result["source"]), str(result["transaction_id"]))
        if key in listed:
            problems.append(f"{_label(key)}: repetido")
        listed[key] = result
    missing = [f"{_label(key)}: ausente" for key in expected if key not in listed]
    for key, result in listed.items():
        obtained = _describe(str(result["status"]), tuple(result["discrepancies"]))
        if key not in expected:
            problems.append(f"{_label(key)}: inesperado ({result['status']})")
            continue
        wanted = _describe(expected[key].status, expected[key].discrepancies)
        if obtained != wanted:
            problems.append(f"{_label(key)}: esperado {wanted}, obtido {obtained}")
    return missing + problems


def _label(key: Key) -> str:
    return f"{key[0]}/{key[1]}"


def _describe(status: str, discrepancies: Sequence[str]) -> str:
    return f"{status} [{', '.join(discrepancies)}]"


def read_csv_export(response: HttpResponse) -> list[dict[str, str]]:
    """Rows of a CSV export (RN-43): ``text/csv``, UTF-8 with BOM, a header line.

    Raises:
        DemoError: Other media type, no BOM or no header.
    """
    content_type = response.headers.get("content-type", "")
    text = response.body.decode("utf-8")
    if not content_type.startswith("text/csv") or not text.startswith(_BOM):
        raise DemoError("a exportação não é um CSV UTF-8 com BOM")
    reader = csv.DictReader(io.StringIO(text.removeprefix(_BOM), newline=""))
    if not reader.fieldnames:
        raise DemoError("a exportação CSV não tem cabeçalho")
    return list(reader)


# ---------------------------------------------------------------- flow


class _Demo:
    """One run of the demo over a transport, writing the progress to ``out``."""

    def __init__(self, transport: Transport, out: TextIO) -> None:
        self._send = transport
        self._out = out

    def _step(self, text: str) -> None:
        self._out.write(f"[ok] {text}\n")

    def _call(
        self,
        method: str,
        path: str,
        expected_status: int,
        *,
        body: bytes | None = None,
        content_type: str | None = None,
        idempotency_key: str | None = None,
    ) -> HttpResponse:
        headers: dict[str, str] = {}
        if content_type is not None:
            headers["Content-Type"] = content_type
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        response = self._send(method, path, body=body, headers=headers)
        if response.status != expected_status:
            route = path.split("?", 1)[0]
            raise DemoError(
                f"{method} {route}: esperado {expected_status}, obtido {response.status}"
            )
        return response

    def _get_json(self, path: str) -> Any:
        return self._call("GET", path, 200).json()

    def run(self) -> None:
        self._health()
        self._require_empty_database()
        self._contracts()
        self._batches()
        self._reconcile()
        original = self._check_listing(EXPECTED_RESULTS)
        adjusted = self._adjust(original[ADJUSTED_KEY])
        current = self._check_listing(EXPECTED_AFTER_ADJUSTMENT)
        self._check_original_preserved(original[ADJUSTED_KEY], adjusted)
        events = self._audit(original, current)
        self._exports(current, events)
        self._summary(current)

    def _health(self) -> None:
        self._call("GET", "/health/live", 200)
        self._call("GET", "/health/ready", 200)
        self._step("GET /health/live e /health/ready: API viva e banco pronto")

    def _require_empty_database(self) -> None:
        """Stop before writing if a contract or a result of the demo sources already exists."""
        contracts = self._get_json("/contracts")
        results = self._get_json("/reconciliation-results")
        if any(item["source"] in DEMO_SOURCES for item in [*contracts, *results]):
            raise DemoError(
                "o banco já tem contrato ou resultado das origens adquirente-alfa ou "
                "gateway-beta; o demo precisa de um banco vazio para elas (por exemplo, "
                "docker compose down -v e suba de novo)"
            )
        self._step("banco sem dados das origens do demo")

    def _contracts(self) -> None:
        for name in CONTRACT_FILES:
            body = (EXAMPLES_DIR / name).read_bytes()
            key = str(uuid.uuid4())
            first = self._call(
                "POST", "/contracts", 201, body=body, content_type=_JSON, idempotency_key=key
            )
            again = self._call(
                "POST", "/contracts", 201, body=body, content_type=_JSON, idempotency_key=key
            )
            if again.body != first.body:
                raise DemoError("POST /contracts: a repetição com a mesma chave mudou a resposta")
        listed = [c for c in self._get_json("/contracts") if c["source"] in DEMO_SOURCES]
        if sorted(c["source"] for c in listed) != sorted(DEMO_SOURCES):
            raise DemoError("GET /contracts: esperado um contrato por origem do demo")
        self._step("POST /contracts com Idempotency-Key: 2 contratos; a repetição não duplicou")

    def _batches(self) -> None:
        for source, batch_type, name in BATCH_FILES:
            body = (EXAMPLES_DIR / name).read_bytes()
            path = "/batches?" + urllib.parse.urlencode(
                {"source": source, "batch_type": batch_type}
            )
            imported = self._call("POST", path, 201, body=body, content_type="text/csv").json()
            if imported["created"] is not True:
                raise DemoError(f"POST /batches ({name}): o lote não foi criado")
            again = self._call("POST", path, 200, body=body, content_type="text/csv").json()
            if again != {**imported, "created": False}:
                raise DemoError(f"POST /batches ({name}): a reimportação não foi idempotente")
        self._step("POST /batches: 4 lotes CSV importados; reimportados sem gravar nada (RN-20)")

    def _reconcile(self) -> None:
        body = json.dumps({"reference_date": REFERENCE_DATE}).encode()
        run = self._call("POST", "/reconciliations", 200, body=body, content_type=_JSON).json()
        ours = [item for item in run if item["source"] in DEMO_SOURCES]
        # The run answer has the status and the outcome; the discrepancies are in the listing.
        statuses = {(item["source"], item["transaction_id"]): item["status"] for item in ours}
        wrong = [
            f"{_label(key)}: esperado {expected.status}, obtido {statuses.get(key, 'ausente')}"
            for key, expected in EXPECTED_RESULTS.items()
            if statuses.get(key) != expected.status
        ] + [f"{_label(key)}: inesperado" for key in statuses if key not in EXPECTED_RESULTS]
        _raise_if(wrong, "POST /reconciliations")
        if any(item["outcome"] != "CREATED" for item in ours):
            raise DemoError("POST /reconciliations: outcome diferente de CREATED")
        self._step(f"POST /reconciliations em {REFERENCE_DATE}: {len(ours)} chaves classificadas")

    def _check_listing(self, expected: Mapping[Key, ExpectedResult]) -> dict[Key, Any]:
        results = self._get_json("/reconciliation-results")
        _raise_if(compare_results(expected, results), "GET /reconciliation-results")
        self._step("GET /reconciliation-results: status e divergências conferem")
        return {
            (item["source"], item["transaction_id"]): item
            for item in results
            if item["source"] in DEMO_SOURCES
        }

    def _adjust(self, original: Mapping[str, Any]) -> Any:
        path = f"/reconciliation-results/{original['result_id']}/adjustments"
        body = json.dumps(
            {"reason": "diferença de valor aceita após conferência (demo)", "author": AUTHOR},
            ensure_ascii=False,
        ).encode()
        key = str(uuid.uuid4())
        first = self._call("POST", path, 201, body=body, content_type=_JSON, idempotency_key=key)
        again = self._call("POST", path, 201, body=body, content_type=_JSON, idempotency_key=key)
        adjusted = first.json()
        if again.body != first.body:
            raise DemoError("ajuste: a repetição com a mesma chave mudou a resposta")
        if (adjusted["status"], adjusted["previous_result_id"]) != (
            "CONCILIADO",
            original["result_id"],
        ):
            raise DemoError("ajuste: o resultado novo não é CONCILIADO apontando o original")
        self._step("POST .../adjustments: ALFA-002 DIVERGENTE -> CONCILIADO; repetição sem efeito")
        return adjusted

    def _check_original_preserved(self, original: Mapping[str, Any], adjusted: Any) -> None:
        kept = self._get_json(f"/reconciliation-results/{original['result_id']}")
        if kept != original:
            raise DemoError("o resultado original foi alterado (RN-30)")
        new = self._get_json(f"/reconciliation-results/{adjusted['result_id']}")
        if new != adjusted:
            raise DemoError("o resultado novo consultado por id difere da resposta do ajuste")
        self._step("GET /reconciliation-results/{id}: original preservado e consultável")

    def _audit(self, original: Mapping[Key, Any], current: Mapping[Key, Any]) -> list[Any]:
        events = self._get_json("/audit-events")
        ids = {item["result_id"] for item in [*original.values(), *current.values()]}
        ours = [event for event in events if event["entity_id"] in ids]
        automatic = [e for e in ours if e["event_type"] == "TRANSICAO_AUTOMATICA"]
        manual = [e for e in ours if e["event_type"] == "AJUSTE"]
        finalized = [k for k, e in EXPECTED_RESULTS.items() if e.status != "PENDENTE"]
        if len(automatic) != len(finalized) or len(manual) != 1 or len(ours) != len(finalized) + 1:
            raise DemoError("GET /audit-events: eventos diferentes dos esperados")
        if (manual[0]["previous_state"], manual[0]["new_state"], manual[0]["author"]) != (
            "DIVERGENTE",
            "CONCILIADO",
            AUTHOR,
        ):
            raise DemoError("GET /audit-events: o evento de ajuste não confere")
        verification = self._get_json("/audit-events/verification")
        if verification["intact"] is not True:
            raise DemoError(f"cadeia de auditoria quebrada: {verification['issue']}")
        self._step(
            f"GET /audit-events: {len(automatic)} transições automáticas e 1 ajuste; "
            "cadeia de auditoria íntegra"
        )
        return list(events)

    def _exports(self, current: Mapping[Key, Any], events: Sequence[Any]) -> None:
        results_csv = read_csv_export(self._call("GET", "/exports/reconciliation-results.csv", 200))
        exported = {
            (row["source"], row["transaction_id"]): row["status"]
            for row in results_csv
            if row["source"] in DEMO_SOURCES
        }
        if exported != {key: item["status"] for key, item in current.items()}:
            raise DemoError("exportação de resultados difere da listagem JSON")
        events_csv = read_csv_export(self._call("GET", "/exports/audit-events.csv", 200))
        if [row["event_id"] for row in events_csv] != [event["event_id"] for event in events]:
            raise DemoError("exportação da trilha difere da listagem JSON")
        self._step(
            f"GET /exports/*.csv: {len(results_csv)} resultados e {len(events_csv)} eventos, "
            "iguais às listagens JSON"
        )

    def _summary(self, current: Mapping[Key, Any]) -> None:
        self._out.write("\nResultados vigentes das origens do demo:\n")
        for (source, transaction_id), item in sorted(current.items()):
            discrepancies = ", ".join(item["discrepancies"])
            line = f"  {source:<15}  {transaction_id}  {item['status']:<10}  {discrepancies}"
            self._out.write(line.rstrip() + "\n")
        self._out.write("\nDemo concluído: todas as verificações passaram.\n")


def _raise_if(problems: Sequence[str], where: str) -> None:
    if problems:
        raise DemoError(f"{where}: " + "; ".join(problems))


def run_demo(transport: Transport, out: TextIO) -> None:
    """Run the whole demo over ``transport``, writing the progress and the summary to ``out``.

    Raises:
        DemoError: The first answer that differs from the expected one.
    """
    _Demo(transport, out).run()


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] = os.environ,
    out: TextIO = sys.stdout,
    transport_factory: Callable[[str], Transport] = UrllibTransport,
) -> int:
    """Command line: 0 when every check passes, 1 otherwise (with the reason)."""
    parser = argparse.ArgumentParser(description="Demo ponta a ponta da API de conciliação.")
    parser.add_argument(
        "--base-url",
        help=f"URL base da API (padrão: ${BASE_URL_ENV} ou {DEFAULT_BASE_URL})",
    )
    arguments = parser.parse_args(argv)
    try:
        base_url = resolve_base_url(arguments.base_url, environ)
        out.write(f"API: {base_url}\n")
        run_demo(transport_factory(base_url), out)
    except DemoError as error:
        out.write(f"\nFALHOU: {error}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
