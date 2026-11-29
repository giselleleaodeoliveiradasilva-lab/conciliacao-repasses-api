"""Pydantic schemas of the API (skill `padrao-api-persistencia` §1).

Strict, ``extra="forbid"`` and frozen (RN-41). They are never used by the domain nor as ORM
models: `conciliacao.api.mappers` converts them explicitly.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from conciliacao.domain.entities import MAX_IDENTIFIER_LENGTH

type BatchTypeName = Literal["settlements", "ledger_entries"]
"""Batch type as written in the API, in lowercase (domain: `BatchType`)."""


class ImportBatchQuery(BaseModel):
    """Query parameters of ``POST /batches`` (RN-41).

    Unknown parameters are rejected; repeated ones are rejected by
    `conciliacao.api.dependencies.reject_repeated_query_parameters`. ``source`` has at most
    128 characters (code points), as given: the source is not normalized (RN-20).
    """

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    source: Annotated[str, Field(max_length=MAX_IDENTIFIER_LENGTH)]
    batch_type: BatchTypeName


class ImportBatchResponse(BaseModel):
    """Reference to the imported batch; ``created`` is false when it already existed (RN-20)."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    source: str
    batch_type: BatchTypeName
    content_hash: str
    created: bool


class ProblemDetails(BaseModel):
    """Error body in the RFC 9457 format (``application/problem+json``, RN-42)."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    type: str
    title: str
    status: int
    detail: str
    instance: str


class BatchIssueOut(BaseModel):
    """One problem of a batch file: physical line, column and reason (RN-41)."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    line: int | None
    field: str | None
    message: str


class BatchValidationProblemDetails(ProblemDetails):
    """`ProblemDetails` of a rejected batch file, with every issue in ``errors`` (RN-41)."""

    errors: list[BatchIssueOut]
