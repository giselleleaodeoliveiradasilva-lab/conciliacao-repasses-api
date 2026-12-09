"""``GET /health/live`` and ``GET /health/ready`` (ADR-0021).

- Liveness: the process answers HTTP; no database, no unit of work. Health check of the
  Docker image.
- Readiness: the database answers ``SELECT 1`` (`DatabaseProbe`, injected through the
  `Wiring`); otherwise `DatabaseUnavailableError` becomes a 503 Problem Details with a fixed
  text (`conciliacao.api.errors`). Health check of the API in the compose file.

Both read no body, refuse query parameters (422, as the other reads) and ignore the
``Idempotency-Key``.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, status

from conciliacao.api.dependencies import get_database_probe, reject_query_parameters
from conciliacao.api.schemas import HealthResponse, ProblemDetails
from conciliacao.application.ports import DatabaseProbe

router = APIRouter()

_PROBLEM = "application/problem+json"
_QUERY_PROBLEM: dict[int | str, dict[str, object]] = {
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        "description": "Parâmetro de query (RN-41).",
        "model": ProblemDetails,
        "content": {_PROBLEM: {}},
    }
}
_OK = HealthResponse(status="ok")


@router.get(
    "/health/live",
    response_model=HealthResponse,
    dependencies=[Depends(reject_query_parameters)],
    summary="Liveness: o processo responde (não consulta o banco)",
    responses=_QUERY_PROBLEM,
)
def live() -> HealthResponse:
    """Always ``{"status": "ok"}`` while the process answers."""
    return _OK


@router.get(
    "/health/ready",
    response_model=HealthResponse,
    dependencies=[Depends(reject_query_parameters)],
    summary="Readiness: o banco responde a SELECT 1",
    responses={
        **_QUERY_PROBLEM,
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "description": "O banco não respondeu; texto fixo, sem detalhes do erro.",
            "model": ProblemDetails,
            "content": {_PROBLEM: {}},
        },
    },
)
def ready(probe: Annotated[DatabaseProbe, Depends(get_database_probe)]) -> HealthResponse:
    """``{"status": "ok"}`` when the database answers; 503 otherwise."""
    probe.ping()
    return _OK
