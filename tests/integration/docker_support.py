"""Docker policy for integration tests: skip by default, fail when Docker is required.

Kept free of fixtures so the decision logic can be unit tested without Docker.
"""

from collections.abc import Mapping

import docker
import pytest
from docker.errors import DockerException

POSTGRES_IMAGE = "postgres:17.6"
"""Exact PostgreSQL image used by every integration test (single source, ADR-0008)."""

REQUIRE_DOCKER_VARIABLE = "REQUIRE_DOCKER"


def docker_unavailable_reason() -> str | None:
    """Return why Docker cannot be used, or ``None`` if the daemon answers."""
    try:
        client = docker.from_env()
    except DockerException as error:
        return f"Docker indisponível ({error})"
    try:
        client.ping()
    except DockerException as error:
        return f"Docker não responde ({error})"
    finally:
        client.close()
    return None


def enforce_docker_policy(reason: str | None, environ: Mapping[str, str]) -> None:
    """Skip, fail or let the test run, depending on Docker availability.

    Args:
        reason: Why Docker is unavailable, or ``None`` when it is available (tests run).
        environ: Environment variables; ``REQUIRE_DOCKER=1`` turns the skip into a failure.

    Raises:
        pytest.fail.Exception: Docker is unavailable and ``REQUIRE_DOCKER=1``.
        pytest.skip.Exception: Docker is unavailable and Docker is not required.
    """
    if reason is None:
        return
    if environ.get(REQUIRE_DOCKER_VARIABLE) == "1":
        pytest.fail(
            f"{reason}; REQUIRE_DOCKER=1 exige os testes de integração. "
            "Inicie o Docker ou remova REQUIRE_DOCKER para pulá-los.",
            pytrace=False,
        )
    pytest.skip(f"{reason}; testes de integração NÃO executados")
