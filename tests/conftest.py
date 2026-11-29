"""Shared pytest configuration."""

import os

from hypothesis import HealthCheck, settings

# Deterministic property tests by default (skill `padrao-testes`: tests are deterministic).
# Set HYPOTHESIS_PROFILE=explore locally to search with fresh random examples.
# Timing limits are disabled in the default profile: examples and assertions are unchanged,
# but a loaded machine (CI, parallel runs) must not turn slowness into failures.
# Other health checks stay on.
settings.register_profile(
    "deterministic",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.register_profile("explore", derandomize=False)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "deterministic"))

# PostgreSQL fixtures (testcontainers) shared by tests/integration and tests/e2e: one
# session-scoped container for both; unit tests never request them.
pytest_plugins = ["tests.postgres_fixtures"]
