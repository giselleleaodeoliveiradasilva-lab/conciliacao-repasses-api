"""Strict CSV reader for import batches (RN-20, RN-41)."""

from conciliacao.infrastructure.csv.batch_reader import (
    DEFAULT_MAX_BYTES,
    MAX_ALLOWED_BYTES,
    parse_batch_csv,
)

__all__ = ["DEFAULT_MAX_BYTES", "MAX_ALLOWED_BYTES", "parse_batch_csv"]
