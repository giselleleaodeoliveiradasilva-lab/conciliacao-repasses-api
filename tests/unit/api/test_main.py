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
def _fresh_import() -> Iterator[None]:
    # Every test imports the module anew; the logging setup it applies is undone afterwards.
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
