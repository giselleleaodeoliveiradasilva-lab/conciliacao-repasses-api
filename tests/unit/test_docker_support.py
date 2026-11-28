"""Unit tests for the integration-test Docker policy (no Docker needed)."""

import pytest

from tests.integration.docker_support import POSTGRES_IMAGE, enforce_docker_policy

_REASON = "Docker indisponível (sem daemon)"


def test_policy_lets_tests_run_when_docker_is_available() -> None:
    # Act / Assert: returns normally, even when Docker is required
    enforce_docker_policy(None, {"REQUIRE_DOCKER": "1"})


@pytest.mark.parametrize(
    "environ",
    [
        pytest.param({}, id="unset"),
        pytest.param({"REQUIRE_DOCKER": "0"}, id="zero"),
        pytest.param({"REQUIRE_DOCKER": ""}, id="empty"),
    ],
)
def test_policy_skips_with_reason_when_docker_is_not_required(environ: dict[str, str]) -> None:
    # Act / Assert
    with pytest.raises(pytest.skip.Exception, match=r"sem daemon.*NÃO executados"):
        enforce_docker_policy(_REASON, environ)


def test_policy_fails_with_reason_when_docker_is_required() -> None:
    # Act / Assert
    with pytest.raises(pytest.fail.Exception, match=r"sem daemon.*REQUIRE_DOCKER=1"):
        enforce_docker_policy(_REASON, {"REQUIRE_DOCKER": "1"})


def test_postgres_image_is_pinned_to_an_exact_version() -> None:
    # Assert
    assert POSTGRES_IMAGE == "postgres:17.6"
