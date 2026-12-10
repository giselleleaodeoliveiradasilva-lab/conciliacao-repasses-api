"""The web interface rendered by a real headless browser (ADR-0023).

The data is written through the API with malicious texts (an HTML tag in the source of the
contract, a spreadsheet formula in a ``transaction_id``, a script in the reason and a tag in
the author), then the page ``/ui`` is opened in a headless Edge or Chrome already installed on
the machine (no new dependency: ``--dump-dom`` prints the DOM after the scripts ran). The page
loads the contracts, the current results and the audit trail by itself, so the dump shows
whether every API text entered the page as text (escaped in the serialized DOM), never as HTML.

The API runs in this process on a loopback port, with the fake unit of work (the rendering does
not depend on PostgreSQL, which the other e2e tests cover) serialized by a lock, the fake clock
and ids, and a database probe that answers. Skipped when no browser is found.

A second page load answers ``GET /contracts`` with a Problem Details whose ``title``,
``detail``, ``errors`` and ``instance`` carry HTML: the error box must show them as text too.
Our API never sends such texts (its details are fixed); the handler is installed only here.

On a CI runner (``CI=true``) the browser runs with ``--no-sandbox``: the browser and its
profile are throwaway and it only opens the loopback API of this test (ADR-0023). Elsewhere
the sandbox stays on.
"""

import os
import shutil
import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from conciliacao.api.app import create_app
from conciliacao.api.dependencies import (
    get_clock,
    get_database_probe,
    get_id_generator,
    get_unit_of_work,
)
from tests.fakes.clock import FakeClock
from tests.fakes.ids import SequentialIdGenerator
from tests.fakes.unit_of_work import FakeUnitOfWork

pytestmark = pytest.mark.e2e

SOURCE = "<img src=x onerror=alert(1)>"
TRANSACTION_ID = '=HYPERLINK("evil","clique")'
REASON = "<script>alert(2)</script>"
AUTHOR = "<b>ana</b>"
BROWSER_TIMEOUT_SECONDS = 90


def _id(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


def _browser() -> str | None:
    """An installed Chromium-based browser (Edge or Chrome), or ``None``."""
    for name in ("msedge", "chrome", "google-chrome", "google-chrome-stable", "chromium"):
        found = shutil.which(name)
        if found:
            return found
    for variable, relative in (
        ("PROGRAMFILES(X86)", "Microsoft/Edge/Application/msedge.exe"),
        ("PROGRAMFILES", "Microsoft/Edge/Application/msedge.exe"),
        ("PROGRAMFILES", "Google/Chrome/Application/chrome.exe"),
    ):
        base = os.environ.get(variable)
        if base and (Path(base) / relative).is_file():
            return str(Path(base) / relative)
    return None


class _ReadyProbe:
    def ping(self) -> None:
        return None


def _app(uow: FakeUnitOfWork | None = None) -> FastAPI:
    application = create_app(sessionmaker())
    uow = uow or FakeUnitOfWork()
    lock = threading.Lock()  # the fake supports one transaction at a time

    def serialized_unit_of_work() -> Iterator[FakeUnitOfWork]:
        with lock:
            yield uow

    clock = FakeClock(datetime(2026, 12, 1, 9, 30, tzinfo=UTC))
    ids = SequentialIdGenerator()
    application.dependency_overrides[get_unit_of_work] = serialized_unit_of_work
    application.dependency_overrides[get_clock] = lambda: clock
    application.dependency_overrides[get_id_generator] = lambda: ids
    application.dependency_overrides[get_database_probe] = _ReadyProbe
    return application


def _write_malicious_texts_through_the_api(application: FastAPI) -> None:
    contract = {
        "source": SOURCE,
        "currency": "BRL",
        "fee_rate": "0.0199",
        "fixed_fee": "0.50",
        "settlement_days": 2,
        "date_tolerance_days": 1,
        "valid_from": "2026-01-01",
        "valid_until": None,
    }
    quoted_id = '"' + TRANSACTION_ID.replace('"', '""') + '"'
    batches = (
        (
            "ledger_entries",
            f"transaction_id,transaction_date,gross_amount,currency\n"
            f"{quoted_id},2026-03-10,100.00,BRL\n",
        ),
        (
            "settlements",
            f"transaction_id,settlement_id,settlement_date,net_amount,currency\n"
            f"{quoted_id},ST-1,2026-03-12,90.00,BRL\n",
        ),
    )
    with TestClient(application) as client:
        assert client.post("/contracts", json=contract).status_code == 201
        for batch_type, body in batches:
            imported = client.post(
                "/batches",
                params={"source": SOURCE, "batch_type": batch_type},
                content=body.encode(),
                headers={"Content-Type": "text/csv"},
            )
            assert imported.status_code == 201, imported.text
        run = client.post("/reconciliations", json={"reference_date": "2026-03-13"})
        assert [item["status"] for item in run.json()] == ["DIVERGENTE"]
        adjusted = client.post(
            f"/reconciliation-results/{_id(1)}/adjustments",
            json={"reason": REASON, "author": AUTHOR},
        )
        assert adjusted.status_code == 201, adjusted.text


class _ContractsBrokenError(Exception):
    """Raised by `_ContractsBrokenUnitOfWork` to answer ``GET /contracts`` with an error."""


class _ContractsBrokenUnitOfWork(FakeUnitOfWork):
    @property
    def contracts(self) -> NoReturn:
        raise _ContractsBrokenError


ERROR_TITLE = "<img src=x onerror=alert(3)>"
ERROR_DETAIL = "<script>alert(4)</script>"
ERROR_FIELD = "<i>campo</i>"
ERROR_MESSAGE = '=HYPERLINK("evil")'
ERROR_INSTANCE = "<u>urn:x</u>"


def _malicious_problem(request: Request, error: Exception) -> JSONResponse:
    body = {
        "type": "about:blank",
        "title": ERROR_TITLE,
        "status": 500,
        "detail": ERROR_DETAIL,
        "instance": ERROR_INSTANCE,
        "errors": [{"line": 2, "field": ERROR_FIELD, "message": ERROR_MESSAGE}],
    }
    return JSONResponse(body, 500, media_type="application/problem+json")


@contextmanager
def _served(application: FastAPI) -> Iterator[str]:
    """Run `application` on a free loopback port; yield its base URL."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(application, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started, "the API did not start"
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        listener.close()


def browser_command(browser: str, profile: Path, url: str, environ: dict[str, str]) -> list[str]:
    """Headless ``--dump-dom`` of `url` with a throwaway `profile`.

    ``--no-sandbox`` only when ``CI`` is ``true`` (ADR-0023).
    """
    command = [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--disable-extensions",
        "--no-first-run",
        "--no-default-browser-check",
        f"--user-data-dir={profile}",
        "--virtual-time-budget=15000",
    ]
    if environ.get("CI") == "true":
        command.append("--no-sandbox")
    return [*command, "--dump-dom", url]


@pytest.fixture
def browser() -> str:
    found = _browser()
    if found is None:
        pytest.skip("nenhum navegador Edge ou Chrome instalado para o teste da interface")
    return found


def _dump(browser: str, url: str, profile: Path) -> str:
    # A throwaway profile: never the user's own browser profile.
    completed = subprocess.run(  # noqa: S603 - fixed arguments, local browser, loopback URL
        browser_command(browser, profile, url, dict(os.environ)),
        capture_output=True,
        timeout=BROWSER_TIMEOUT_SECONDS,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr.decode("utf-8", "replace")[-2000:]
    return completed.stdout.decode("utf-8")


@pytest.fixture
def dom(browser: str, tmp_path: Path) -> str:
    application = _app()
    _write_malicious_texts_through_the_api(application)
    with _served(application) as base_url:
        return _dump(browser, f"{base_url}/", tmp_path / "profile")


@pytest.fixture
def error_dom(browser: str, tmp_path: Path) -> str:
    application = _app(_ContractsBrokenUnitOfWork())
    application.add_exception_handler(_ContractsBrokenError, _malicious_problem)
    with _served(application) as base_url:
        return _dump(browser, f"{base_url}/ui", tmp_path / "profile")


def test_page_loads_everything_from_the_api_and_shows_html_and_formulas_literally(
    dom: str,
) -> None:
    # Assert: the page rendered the API answers (root redirected to /ui, lists loaded)
    assert "Conciliação e Auditoria de Repasses" in dom
    assert "API pronta" in dom
    assert "CONCILIADO" in dom
    assert "AJUSTE" in dom
    # Assert: every malicious text is a text node (escaped in the serialized DOM), never HTML
    assert "&lt;img src=x onerror=alert(1)&gt;" in dom
    assert "<img" not in dom
    assert TRANSACTION_ID in dom
    assert "&lt;script&gt;alert(2)&lt;/script&gt;" in dom
    assert "<script>alert(2)" not in dom
    assert "&lt;b&gt;ana&lt;/b&gt;" in dom
    assert "<b>" not in dom


def test_error_box_shows_a_malicious_problem_details_literally(error_dom: str) -> None:
    # Assert: the error was rendered (title, detail, the issue table and the occurrence)
    assert "Erro 500" in error_dom
    assert "&lt;img src=x onerror=alert(3)&gt;" in error_dom
    assert "&lt;script&gt;alert(4)&lt;/script&gt;" in error_dom
    assert "&lt;i&gt;campo&lt;/i&gt;" in error_dom
    assert ERROR_MESSAGE in error_dom
    assert "&lt;u&gt;urn:x&lt;/u&gt;" in error_dom
    # Assert: none of them became an element
    assert "<img" not in error_dom
    assert "<i>" not in error_dom
    assert "<u>" not in error_dom
    assert "<script>alert(4)" not in error_dom


@pytest.mark.parametrize(
    ("environ", "sandboxed"),
    [({}, True), ({"CI": "false"}, True), ({"CI": "1"}, True), ({"CI": "true"}, False)],
)
def test_browser_sandbox_is_disabled_only_on_ci(environ: dict[str, str], sandboxed: bool) -> None:
    # Act
    command = browser_command("browser", Path("profile"), "http://127.0.0.1:1/", environ)
    # Assert
    assert ("--no-sandbox" not in command) is sandboxed
    assert command[-2:] == ["--dump-dom", "http://127.0.0.1:1/"]
