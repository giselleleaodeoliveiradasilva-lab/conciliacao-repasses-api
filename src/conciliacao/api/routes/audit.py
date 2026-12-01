"""``GET /audit-events`` and ``GET /audit-events/verification`` (RN-31 to RN-33; ADR-0016).

Thin, read-only routes: each calls one use case (`ListAuditEvents` or `VerifyAuditChain`)
and maps the result. Neither takes query parameters (422, as in ``/contracts``) nor
paginates. The verification is a report: an intact chain and a broken one are both
answered with 200.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, status

from conciliacao.api.dependencies import get_unit_of_work, reject_query_parameters
from conciliacao.api.mappers import to_audit_chain_verification_response, to_audit_event_response
from conciliacao.api.schemas import (
    AuditChainVerificationResponse,
    AuditEventResponse,
    ProblemDetails,
)
from conciliacao.application.audit import ListAuditEvents, VerifyAuditChain
from conciliacao.application.ports import UnitOfWork

router = APIRouter()

_QUERY_PROBLEM: dict[int | str, dict[str, object]] = {
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        "description": "Parâmetro de query (RN-41).",
        "model": ProblemDetails,
        "content": {"application/problem+json": {}},
    }
}


@router.get(
    "/audit-events",
    response_model=list[AuditEventResponse],
    dependencies=[Depends(reject_query_parameters)],
    summary="Lista a trilha de auditoria",
    responses=_QUERY_PROBLEM,
)
def list_audit_events(
    uow: Annotated[UnitOfWork, Depends(get_unit_of_work)],
) -> list[AuditEventResponse]:
    """Every event in insertion order, which is the chain order (RN-33)."""
    return [to_audit_event_response(event) for event in ListAuditEvents(uow).execute()]


@router.get(
    "/audit-events/verification",
    response_model=AuditChainVerificationResponse,
    dependencies=[Depends(reject_query_parameters)],
    summary="Verifica a cadeia de hash da trilha de auditoria",
    responses=_QUERY_PROBLEM,
)
def verify_audit_chain(
    uow: Annotated[UnitOfWork, Depends(get_unit_of_work)],
) -> AuditChainVerificationResponse:
    """Recompute the whole chain and report it intact or its first inconsistent event."""
    return to_audit_chain_verification_response(VerifyAuditChain(uow).execute())
