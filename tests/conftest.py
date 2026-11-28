"""Shared pytest configuration."""

import os

from hypothesis import settings

# Deterministic property tests by default (skill `padrao-testes`: tests are deterministic).
# Set HYPOTHESIS_PROFILE=explore locally to search with fresh random examples.
settings.register_profile("deterministic", derandomize=True)
settings.register_profile("explore", derandomize=False)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "deterministic"))
