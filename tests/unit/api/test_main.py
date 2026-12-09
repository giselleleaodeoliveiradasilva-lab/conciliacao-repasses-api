"""Tests of the ASGI entry point `conciliacao.api.main` (configuration from the environment).

``DATABASE_URL`` is read once, when the module is imported (the app starts); creating the
engine does not connect, so no database is needed here.
"""

import importlib
import sys
from collections.abc import Iterator
from types import ModuleType

import pytest
import structlog
from fastapi import FastAPI

_MODULE = "conciliacao.api.main"


@pytest.fixture(autouse=True)
def _fresh_import(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # Every test imports the module anew; the logging setup it applies is undone afterwards.
    # A limit set in the developer's environment must not leak into the tests.
    monkeypatch.delenv("CONCILIACAO_MAX_UPLOAD_BYTES", raising=False)
    sys.modules.pop(_MODULE, None)
    yield
    sys.modules.pop(_MODULE, None)
    structlog.reset_defaults()


def _import_main() -> ModuleType:
    return importlib.import_module(_MODULE)


def test_main_builds_the_app_from_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:secret@localhost:5432/db")
    # Act
    main = _import_main()
    # Assert
    assert isinstance(main.app, FastAPI)


def test_main_fails_with_a_clear_message_without_database_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    monkeypatch.delenv("DATABASE_URL", raising=False)
    # Act / Assert
    with pytest.raises(RuntimeError, match="DATABASE_URL is not set"):
        _import_main()


@pytest.mark.parametrize("value", ["", "   "])
def test_main_fails_with_a_clear_message_with_blank_database_url(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", value)
    # Act / Assert
    with pytest.raises(RuntimeError, match="DATABASE_URL is not set"):
        _import_main()


_PASSWORD = "s3cr3t-Pa55w0rd"  # noqa: S105 - fictitious, only checked for absence


def test_rn41_main_injects_the_configured_upload_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:secret@localhost:5432/db")
    monkeypatch.setenv("CONCILIACAO_MAX_UPLOAD_BYTES", "2048")
    # Act
    main = _import_main()
    # Assert: the streaming limit of the route comes from the configuration
    assert main.app.state.wiring.max_body_bytes == 2048


def test_rn41_main_uses_10_mib_when_the_upload_limit_is_not_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:secret@localhost:5432/db")
    monkeypatch.delenv("CONCILIACAO_MAX_UPLOAD_BYTES", raising=False)
    # Act
    main = _import_main()
    # Assert
    assert main.app.state.wiring.max_body_bytes == 10_485_760  # 10 * 1024 * 1024


def test_rn41_main_fails_without_the_password_with_an_invalid_upload_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", f"postgresql+psycopg://user:{_PASSWORD}@localhost/db")
    monkeypatch.setenv("CONCILIACAO_MAX_UPLOAD_BYTES", "0")
    # Act
    with pytest.raises(RuntimeError, match="CONCILIACAO_MAX_UPLOAD_BYTES") as caught:
        _import_main()
    # Assert
    assert _PASSWORD not in str(caught.value)
