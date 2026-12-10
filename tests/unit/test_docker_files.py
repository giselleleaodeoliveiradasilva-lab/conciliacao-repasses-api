"""Checks of the Docker files that a wrong edit would silently break (ADR-0021).

Text checks only (no Docker needed): the compose database uses the same pinned PostgreSQL
image as the tests, the API waits for the database and the migration, the image runs as a
non-root user without dev dependencies, and the example environment holds no real secret.
The stack itself is validated by ``docker compose up --build`` (see the README).
"""

import fnmatch
import re
from pathlib import Path

import pytest

from tests.integration.docker_support import POSTGRES_IMAGE

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
ENV_EXAMPLE = (ROOT / ".env.example").read_text(encoding="utf-8")
DOCKERIGNORE = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()


def test_compose_uses_the_same_pinned_postgres_image_as_the_tests() -> None:
    # Assert
    assert re.findall(r"image:\s*(postgres:\S+)", COMPOSE) == [POSTGRES_IMAGE]
    assert POSTGRES_IMAGE == "postgres:17.6"


def test_compose_api_waits_for_a_healthy_database_and_a_finished_migration() -> None:
    # Assert
    api = COMPOSE.split("\n  api:\n", 1)[1]
    assert re.search(r"db:\s*\n\s*condition: service_healthy", api)
    assert re.search(r"migrate:\s*\n\s*condition: service_completed_successfully", api)
    assert '"alembic", "upgrade", "head"' in COMPOSE
    assert "/health/ready" in api


def test_compose_publishes_the_api_only_on_localhost() -> None:
    # Assert: the API has no authentication (MVP)
    assert re.findall(r'-\s*"([^"]*):8000"', COMPOSE) == ["127.0.0.1:8000"]


def test_dockerfile_runs_as_non_root_without_dev_dependencies() -> None:
    # Assert
    assert re.search(r"^USER app$", DOCKERFILE, re.MULTILINE)
    assert DOCKERFILE.count("--no-dev") == 2
    assert "HEALTHCHECK" in DOCKERFILE
    assert "/health/live" in DOCKERFILE


def test_env_example_has_only_fictitious_values() -> None:
    # Assert: the password is a placeholder that says so
    (password,) = re.findall(r"^POSTGRES_PASSWORD=(.*)$", ENV_EXAMPLE, re.MULTILINE)
    assert "ficticia" in password


def test_dockerignore_excludes_local_and_secret_files() -> None:
    # Assert
    assert {".git", ".venv", ".env", ".env.*", "tests", "**/__pycache__"} <= set(DOCKERIGNORE)


def _ignored(path: str) -> bool:
    """Whether a ``.dockerignore`` pattern would leave `path` out of the build context.

    Conservative: a pattern is tried against every run of consecutive path segments (a match
    on a directory excludes what is inside it), with the ``**/`` prefix dropped.
    """
    parts = path.split("/")
    runs = ["/".join(parts[i:j]) for i in range(len(parts)) for j in range(i + 1, len(parts) + 1)]
    patterns = [line.strip().removeprefix("**/") for line in DOCKERIGNORE]
    return any(
        fnmatch.fnmatchcase(run, pattern)
        for pattern in patterns
        if pattern and not pattern.startswith("#")
        for run in runs
    )


@pytest.mark.parametrize("name", ["index.html", "app.js", "styles.css"])
def test_dockerignore_keeps_the_web_interface_files_in_the_build_context(name: str) -> None:
    # Assert: the image installs the wheel built from src/, static files included (ADR-0023)
    assert not _ignored(f"src/conciliacao/api/static/{name}")
    assert "COPY src ./src" in DOCKERFILE


def test_dockerignore_check_detects_an_excluded_file() -> None:
    # Assert: the helper above does see the exclusions that exist
    assert _ignored("tests/unit/test_docker_files.py")
    assert _ignored("src/conciliacao/__pycache__/x.pyc")
