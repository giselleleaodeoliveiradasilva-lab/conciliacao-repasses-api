"""Pydantic schemas of the API (skill `padrao-api-persistencia` §1).

Strict, ``extra="forbid"`` and frozen (RN-41). They are never used by the domain nor as ORM
models: `conciliacao.api.mappers` converts them explicitly.
"""

from collections.abc import Callable
from datetime import date
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    WithJsonSchema,
    field_validator,
)
from pydantic_core import PydanticCustomError

from conciliacao.application.audit import AuditChainIssue
from conciliacao.application.reconciliation import KeyOutcome
from conciliacao.domain.audit import AuditEntityType, AuditEventType
from conciliacao.domain.entities import MAX_IDENTIFIER_LENGTH
from conciliacao.domain.input_formats import (
    InvalidInputFormatError,
    parse_amount,
    parse_fee_rate,
    parse_iso_date,
    source_problems,
)
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus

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


# ---------------------------------------------------------------- contracts


def _format_check(parse: Callable[[str], object]) -> AfterValidator:
    """Check a text with a parser of `conciliacao.domain.input_formats`; keep the text.

    The parsed value is discarded here and rebuilt by `conciliacao.api.mappers`, so the
    schema stays a plain description of the JSON. The error message is the parser's fixed
    reason, which never contains the value (RN-41).
    """

    def check(text: str) -> str:
        try:
            parse(text)
        except InvalidInputFormatError as error:
            raise PydanticCustomError("invalid_format", error.reason) from None
        return text

    return AfterValidator(check)


def _check_source(source: str) -> str:
    # Same rules as the source of a batch (RN-20, RN-41), reported together.
    problems = source_problems(source)
    if problems:
        raise PydanticCustomError("invalid_source", "; ".join(problems))
    return source


def _parse_term_amount(text: str) -> object:
    return parse_amount(text, allow_zero=True)  # fixed fee and tolerance may be 0 (RN-04/05)


# Plain aliases, not ``type`` statements: Pydantic turns a ``type`` alias into a named
# definition (``$defs``), and the body of ``POST /contracts`` is documented with the inline
# schema of `ContractIn` (it is read by a dependency, see `conciliacao.api.routes.contracts`).
SourceText = Annotated[
    str,
    AfterValidator(_check_source),
    Field(description="Origem: sem espaço/TAB nas bordas, sem NUL, até 128 caracteres."),
]
CurrencyText = Annotated[
    str,
    Field(description="Moeda ISO 4217: exatamente 3 letras maiúsculas (RN-02).", examples=["BRL"]),
]
FeeRateText = Annotated[
    str,
    _format_check(parse_fee_rate),
    Field(description="Fração com até 6 casas, 0 <= taxa < 1.", examples=["0.0199"]),
]
TermAmountText = Annotated[
    str,
    _format_check(_parse_term_amount),
    Field(description="Valor com até 2 casas, >= 0.", examples=["0.50"]),
]
IsoDateText = Annotated[
    str,
    _format_check(parse_iso_date),
    Field(
        description="Data AAAA-MM-DD, de 1900-01-01 a 2999-12-31 (RN-41).",
        examples=["2026-01-01"],
        json_schema_extra={"format": "date"},
    ),
]
MAX_DAY_COUNT = 3_650
"""Business ceiling of `settlement_days` and `date_tolerance_days` (RN-41, ADR-0019)."""
DayCount = Annotated[
    int,
    Field(
        ge=0,
        le=MAX_DAY_COUNT,
        description="Dias corridos, de 0 a 3650 (RN-41).",
        examples=[2],
    ),
]


def _without_default(schema: dict[str, Any]) -> None:
    schema.pop("default", None)


class ContractIn(BaseModel):
    """Body of ``POST /contracts`` (RN-04 to RN-06, RN-17, RN-41).

    Money terms and the fee rate travel as strings in strict formats (RN-01): JSON numbers
    are rejected. Dates are strict ``YYYY-MM-DD`` strings (RN-40). `amount_tolerance` is
    optional by omission only (default 0.00 in the contract currency, RN-05); `valid_until`
    must be given, ``null`` meaning indefinitely valid (RN-06). ``valid_from <= valid_until``
    is not checked (decision of increment 3a). The currency format is checked by the domain
    (RN-02). Day counts go up to `MAX_DAY_COUNT` and dates lie between 1900-01-01 and
    2999-12-31, the business ceilings of RN-41; beyond them, a 422 here (ADR-0019).
    """

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    source: SourceText
    currency: CurrencyText
    fee_rate: FeeRateText
    fixed_fee: TermAmountText
    # Optional by omission only: an explicit null is rejected below, so the schema announces
    # a plain string, without ``null`` nor a ``default`` (RN-05).
    amount_tolerance: Annotated[
        TermAmountText | None,
        WithJsonSchema(
            {
                "type": "string",
                "description": "Valor com até 2 casas, >= 0. Opcional: omitida, vale 0.00; "
                "null é rejeitado.",
                "examples": ["0.05"],
            }
        ),
        Field(json_schema_extra=_without_default),
    ] = None
    settlement_days: DayCount
    date_tolerance_days: DayCount
    valid_from: IsoDateText
    valid_until: IsoDateText | None

    @field_validator("amount_tolerance", mode="before")
    @classmethod
    def _tolerance_not_null(cls, value: object) -> object:
        # Runs only when the field is given: an omitted tolerance keeps the default.
        if value is None:
            raise PydanticCustomError(
                "null_not_allowed", "must be a string when given; omit it for 0.00"
            )
        return value


class ReconciliationIn(BaseModel):
    """Body of ``POST /reconciliations`` (RN-40, RN-41).

    `reference_date` is required, as a strict ``YYYY-MM-DD`` string of an existing date;
    anything else (``null``, a number, a date with time or zone) is a 422.
    """

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    reference_date: IsoDateText


class ManualActionIn(BaseModel):
    """Body of the adjustment and of the reversal of a result (RN-30, RN-31; ADR-0018).

    Only the types are checked here: non-blank text, the limits (reason up to 1,000
    characters, author up to 128) and the refusal of the engine author ``sistema`` are
    domain rules (`ManualCorrection`, 422 with a fixed text). There is no authentication in
    the MVP: the author is what the client states.
    """

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    reason: Annotated[
        str, Field(description="Motivo: texto não vazio, até 1.000 caracteres (RN-30).")
    ]
    author: Annotated[
        str,
        Field(
            description="Autor: texto não vazio, até 128 caracteres; 'sistema' é recusado "
            "(RN-31). Informado pelo cliente, sem autenticação no MVP."
        ),
    ]


# Discrepancy types travel as their (Portuguese) values. The model is strict, and a strict
# enum only accepts enum instances, never the JSON string: this field alone is lax, which
# still refuses anything but one of the exact values (e.g. "valor").
LaxDiscrepancy = Annotated[DiscrepancyType, Field(strict=False)]

# Status a DUPLICADO result may be resolved into (RN-14, RN-30), as a literal of strings and
# not a subset of `ReconciliationStatus`: a literal of enum members refuses the JSON string
# and does not take ``strict=False``. A plain alias, not a ``type`` statement, so that OpenAPI
# shows the two values in the body instead of a component of its own. The route converts it
# to `ReconciliationStatus`.
ResolutionStatus = Literal["CONCILIADO", "DIVERGENTE"]


class ResolutionIn(BaseModel):
    """Body of the resolution of a ``DUPLICADO`` result (RN-11 to RN-14, RN-30; ADR-0018).

    `new_status` must be ``CONCILIADO`` or ``DIVERGENTE``, as exact JSON strings; any other
    value (``PENDENTE``, ``DUPLICADO``, ``conciliado``) is refused here, a 422 of the body
    before the domain, the claim of the key and any lock or read (ADR-0018 D7). The domain
    still refuses those transitions (RN-30) as a defense. `discrepancies` is optional (``[]``
    when omitted); for ``DIVERGENTE`` at least one is needed, and the rules on them, on the
    reason and on the author are checked by the domain (`ManualCorrection`, 422), as in
    `ManualActionIn`.
    """

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    new_status: Annotated[
        ResolutionStatus,
        Field(description="CONCILIADO ou DIVERGENTE; qualquer outro valor é recusado (422)."),
    ]
    discrepancies: Annotated[
        list[LaxDiscrepancy],
        Field(
            description="Opcional (padrão []). Para DIVERGENTE: ao menos uma, sem repetição, "
            "sem DUPLICIDADE e sem VALOR junto de MOEDA; para CONCILIADO: nenhuma."
        ),
    ] = []
    reason: Annotated[
        str, Field(description="Motivo: texto não vazio, até 1.000 caracteres (RN-30).")
    ]
    author: Annotated[
        str,
        Field(
            description="Autor: texto não vazio, até 128 caracteres; 'sistema' é recusado "
            "(RN-31). Informado pelo cliente, sem autenticação no MVP."
        ),
    ]


class ContractResponse(BaseModel):
    """A stored contract, in the same format for ``POST`` and ``GET /contracts``.

    Money terms always have 2 places and the fee rate 6 places, as strings (RN-01, RN-04);
    `amount_tolerance` is always present (RN-05); `valid_until` is ``null`` when the
    contract is indefinitely valid (RN-06).
    """

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    source: str
    currency: str
    fee_rate: str
    fixed_fee: str
    amount_tolerance: str
    settlement_days: int
    date_tolerance_days: int
    valid_from: date
    valid_until: date | None


# ---------------------------------------------------------------- reconciliation and audit
# Status, outcome and event values travel as the enum values (statuses in Portuguese).


class ReconciledKeyResponse(BaseModel):
    """Outcome of ``POST /reconciliations`` for one key (RN-23, RN-30; ADR-0016).

    `status` is the status of the current stored result after the run; `outcome` says what
    the run did with the key (`KeyOutcome`).
    """

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    source: str
    transaction_id: str
    status: ReconciliationStatus
    outcome: KeyOutcome


class ReconciliationResultResponse(BaseModel):
    """A stored result of one key (RN-12, RN-30; ADR-0016, ADR-0018).

    The same format in ``GET /reconciliation-results`` (the current result of each key),
    ``GET /reconciliation-results/{result_id}`` (any result, current or not, with no field
    telling which) and the answer of the manual actions (the new result).
    `discrepancies` keeps the fixed order of `DiscrepancyType` (may be empty);
    `previous_result_id` is ``null`` for the first result of the key.
    """

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    result_id: UUID
    source: str
    transaction_id: str
    status: ReconciliationStatus
    discrepancies: list[DiscrepancyType]
    reference_date: date
    previous_result_id: UUID | None


class AuditEventResponse(BaseModel):
    """One event of the audit trail, with every field it stores (RN-31, RN-33; ADR-0016).

    `occurred_at` is written as in the canonical JSON of the hash (RN-33): ISO 8601 in UTC,
    with microseconds and ``Z``, so a client can recompute `hash` from these fields.
    """

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    event_id: UUID
    event_type: AuditEventType
    entity_type: AuditEntityType
    entity_id: UUID
    previous_state: ReconciliationStatus | None
    new_state: ReconciliationStatus
    reason: str | None
    author: str
    occurred_at: Annotated[
        str,
        Field(
            description="Instante em UTC, ISO 8601 com microssegundos e Z (RN-33, RN-40).",
            examples=["2026-11-30T12:34:56.123456Z"],
        ),
    ]
    correlation_id: UUID
    previous_hash: str
    hash: str


class AuditChainVerificationResponse(BaseModel):
    """Report of the chain verification (RN-33; ADR-0016).

    Intact (also for an empty chain): ``intact`` true and the other fields ``null``.
    Otherwise the first inconsistent event, its 1-based position and the reason.
    """

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    intact: bool
    event_id: UUID | None
    position: int | None
    issue: AuditChainIssue | None


class HealthResponse(BaseModel):
    """Body of the health checks (``GET /health/live`` and ``GET /health/ready``, ADR-0021)."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    status: Literal["ok"]
