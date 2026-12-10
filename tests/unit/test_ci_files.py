"""Checks of the CI files that a wrong edit would silently weaken (D8, ADR-0022).

Text checks only, like ``test_docker_files.py``: every action pinned by a full commit SHA with
its version in a comment, read-only token, cancellation of older runs of the same ref, time
limits, the quality gates (``--locked``, format check, lint, types, layers, the tests with
``REQUIRE_DOCKER=1`` and the traceability ``--check``) and a smoke job that always tears the
stack down. The workflow itself is validated with ``actionlint`` (see ADR-0022).
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
DEPENDABOT = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
USES = re.findall(r"^\s*(?:-\s+)?uses:\s*(.+)$", WORKFLOW, re.MULTILINE)


def _job(name: str) -> str:
    """Text of one job: from its key to the next job key (two-space indent) or the end."""
    match = re.search(rf"^  {name}:\n(.*?)(?=^  \S|\Z)", WORKFLOW, re.MULTILINE | re.DOTALL)
    assert match, name
    return match.group(1)


def test_every_action_is_pinned_by_a_full_commit_sha_with_the_version_in_a_comment() -> None:
    # Assert
    assert USES
    for use in USES:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+", use), use


def test_workflow_token_is_read_only_and_older_runs_of_the_ref_are_cancelled() -> None:
    # Assert
    assert re.search(r"^permissions:\n  contents: read\n", WORKFLOW, re.MULTILINE)
    assert "write" not in WORKFLOW
    assert re.search(r"^concurrency:\n.*\$\{\{ github\.ref \}\}", WORKFLOW, re.MULTILINE)
    assert "cancel-in-progress: true" in WORKFLOW


def test_workflow_runs_on_pushes_to_main_and_on_pull_requests() -> None:
    # Assert
    assert re.search(r"^on:\n  push:\n    branches: \[main\]\n  pull_request:\n", WORKFLOW, re.M)


def test_every_job_has_a_time_limit() -> None:
    # Assert
    jobs = re.findall(r"^  (\w[\w-]*):\n", WORKFLOW.split("\njobs:\n", 1)[1], re.MULTILINE)
    assert jobs == ["quality", "smoke"]
    for job in jobs:
        assert re.search(r"^    timeout-minutes: \d+$", _job(job), re.MULTILINE), job


def test_quality_job_runs_every_gate_with_docker_required() -> None:
    # Arrange
    quality = _job("quality")
    # Assert
    for command in (
        "uv sync --locked",
        "uv run ruff format --check .",
        "uv run ruff check .",
        "uv run mypy",
        "uv run lint-imports",
        "uv run pytest",
        "uv run python scripts/gerar_rastreabilidade.py --check",
    ):
        assert command in quality, command
    assert 'REQUIRE_DOCKER: "1"' in quality
    assert "--no-cov" not in quality  # the fail_under of pyproject.toml applies


def test_smoke_job_builds_runs_the_demo_and_always_removes_the_stack() -> None:
    # Arrange
    smoke = _job("smoke")
    # Assert
    assert "docker compose --env-file .env.example build" in smoke
    assert "docker compose --env-file .env.example up -d" in smoke
    assert "examples/demo.py" in smoke
    (teardown,) = [step for step in smoke.split("- name:") if "down -v" in step]
    assert "if: always()" in teardown  # also after a failed step
    assert "docker compose --env-file .env.example down -v" in teardown
    assert "push" not in smoke  # nothing is published to a registry


def test_dependabot_covers_actions_docker_and_python_with_groups() -> None:
    # Assert
    ecosystems = re.findall(r'package-ecosystem: "([\w-]+)"', DEPENDABOT)
    assert ecosystems == ["github-actions", "docker", "uv"]
    assert DEPENDABOT.count("groups:") == len(ecosystems)


def test_smoke_job_checks_the_web_interface_after_the_stack_is_up() -> None:
    # Arrange
    smoke = _job("smoke")
    # Assert: redirect and CSP of /ui, before the stack is torn down (ADR-0023)
    assert "http://127.0.0.1:8000/ui" in smoke
    assert "content-security-policy: default-src 'self'" in smoke
    assert smoke.index("/ui") < smoke.index("down -v")
