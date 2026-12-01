"""Surface of the ports (RN-16, RN-23, RN-32).

RN-32: the audit trail and the reconciliation results are append-only, so their repository
ports expose only insertion and reading, never an update or a removal. RN-23: the run lock
only serializes reconciliation runs; it reads and writes nothing.
"""

import inspect

import pytest

from conciliacao.application.ports import (
    AuditEventRepository,
    Clock,
    IdGenerator,
    ReconciliationResultRepository,
    ReconciliationRunLock,
)


def _public_methods(port: type) -> set[str]:
    return {
        name
        for name, member in inspect.getmembers(port, inspect.isfunction)
        if not name.startswith("_")
    }


@pytest.mark.parametrize(
    ("port", "methods"),
    [
        pytest.param(
            AuditEventRepository,
            {"add", "last_for_append", "list_all", "list_for_verification"},
            id="events",
        ),
        pytest.param(
            ReconciliationResultRepository,
            {"add", "current", "find_by_id", "list_all"},
            id="results",
        ),
    ],
)
def test_rn32_append_only_repositories_expose_only_insert_and_read(
    port: type, methods: set[str]
) -> None:
    # Act / Assert
    assert _public_methods(port) == methods


@pytest.mark.parametrize(
    ("port", "methods"),
    [pytest.param(Clock, {"now"}, id="clock"), pytest.param(IdGenerator, {"new_id"}, id="ids")],
)
def test_rn16_time_and_identifiers_come_from_injected_ports(port: type, methods: set[str]) -> None:
    # Act / Assert
    assert _public_methods(port) == methods


def test_rn23_run_lock_port_only_acquires_the_lock() -> None:
    # Act / Assert
    assert _public_methods(ReconciliationRunLock) == {"acquire"}
