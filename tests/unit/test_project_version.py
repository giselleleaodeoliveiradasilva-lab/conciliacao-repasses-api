"""The version of the project is the same everywhere it is written (D10, 1.0.0).

``pyproject.toml`` is the source; the lock file records it for the project package and the
OpenAPI document of the API shows it. A release that forgets one of them fails here.
"""

import tomllib
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from conciliacao.api.app import create_app

ROOT = Path(__file__).resolve().parents[2]


def _project_version() -> str:
    with (ROOT / "pyproject.toml").open("rb") as file:
        return str(tomllib.load(file)["project"]["version"])


def test_project_version_is_1_0_0() -> None:
    # Assert
    assert _project_version() == "1.0.0"


def test_lock_file_records_the_project_version() -> None:
    # Arrange
    with (ROOT / "uv.lock").open("rb") as file:
        packages = tomllib.load(file)["package"]
    # Act
    (project,) = [package for package in packages if package["name"] == "conciliacao"]
    # Assert
    assert project["version"] == _project_version()


def test_openapi_document_shows_the_project_version() -> None:
    # Arrange: no request reaches the database
    client = TestClient(create_app(sessionmaker()))
    # Act
    info = client.get("/openapi.json").json()["info"]
    # Assert
    assert info["version"] == _project_version()
