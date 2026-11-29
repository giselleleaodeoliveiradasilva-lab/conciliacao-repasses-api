"""Explicit mapping between API schemas and domain/application types (skill §1)."""

from conciliacao.api.schemas import BatchIssueOut, BatchTypeName, ImportBatchResponse
from conciliacao.application.import_batch import ImportBatchResult
from conciliacao.domain.batch import BatchType
from conciliacao.domain.errors import BatchValidationIssue

_BATCH_TYPES: dict[BatchTypeName, BatchType] = {
    "settlements": BatchType.SETTLEMENTS,
    "ledger_entries": BatchType.LEDGER_ENTRIES,
}
_BATCH_TYPE_NAMES: dict[BatchType, BatchTypeName] = {
    domain: name for name, domain in _BATCH_TYPES.items()
}


def to_batch_type(name: BatchTypeName) -> BatchType:
    """Domain `BatchType` of the lowercase name used by the API."""
    return _BATCH_TYPES[name]


def to_import_batch_response(result: ImportBatchResult) -> ImportBatchResponse:
    """Response of ``POST /batches``, with the batch type in lowercase."""
    batch = result.batch
    return ImportBatchResponse(
        source=batch.source,
        batch_type=_BATCH_TYPE_NAMES[batch.batch_type],
        content_hash=batch.content_hash,
        created=result.created,
    )


def to_batch_issues_out(issues: tuple[BatchValidationIssue, ...]) -> list[BatchIssueOut]:
    """Items of the ``errors`` extension; issue messages never echo file content (RN-41)."""
    return [
        BatchIssueOut(line=issue.line, field=issue.field, message=issue.message) for issue in issues
    ]
