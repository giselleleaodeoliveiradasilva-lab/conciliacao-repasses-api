"""Configuration of the API process, read from environment variables (ADR-0021).

Imported only by the entry point `conciliacao.api.main` (import-linter contract); the other
layers receive the values by parameter (`create_app`, `create_database_engine`).

- ``DATABASE_URL`` (required): e.g. ``postgresql+psycopg://user:password@host:5432/db``. Kept
  as `SecretStr`, so the representation of the settings never shows it.
- ``CONCILIACAO_MAX_UPLOAD_BYTES`` (optional, default 10 MiB): maximum size of an import file
  (RN-41), ASCII digits only, from 1 to 100 MiB (inclusive).

An invalid configuration raises `InvalidSettingsError` with a fixed text per variable: the
Pydantic error (which quotes the value received, possibly the URL with its password) is
neither in the message nor chained.
"""

import re
from typing import Annotated

from pydantic import BeforeValidator, Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_MAX_UPLOAD_BYTES = 10_485_760
"""10 MiB, the same value as the CSV reader default (`DEFAULT_MAX_BYTES`, fixed by a test)."""

MAX_UPLOAD_BYTES_CEILING = 104_857_600
"""100 MiB, inclusive (decision of the user, ADR-0021): the body is held whole in memory and
then decoded and read. Same value as `MAX_ALLOWED_BYTES`, checked by `create_app` (fixed by
a test); a literal because this module cannot import the infrastructure."""

DATABASE_URL_VARIABLE = "DATABASE_URL"
MAX_UPLOAD_BYTES_VARIABLE = "CONCILIACAO_MAX_UPLOAD_BYTES"

_DIGITS = re.compile(r"[0-9]+")

_MESSAGES = {
    DATABASE_URL_VARIABLE: (
        "DATABASE_URL is not set: export it before starting the API, "
        "e.g. DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/conciliacao"
    ),
    MAX_UPLOAD_BYTES_VARIABLE: (
        "CONCILIACAO_MAX_UPLOAD_BYTES must be a positive integer number of bytes "
        "(ASCII digits only, from 1 to 104857600 = 100 MiB), e.g. 10485760 for 10 MiB"
    ),
}


class InvalidSettingsError(RuntimeError):
    """The environment does not hold a valid configuration; the API does not start."""


def _required_text(value: object) -> object:
    # Blank means "not set", as before the settings existed; the edges are not part of a URL.
    text = value.strip() if isinstance(value, str) else value
    if text == "":
        raise ValueError("blank")
    return text


def _positive_byte_count(value: object) -> int:
    # Environment values are text. Digits only: the lax int parsing would accept "10.0",
    # "1_000", "+10" or " 10 ".
    if not isinstance(value, str) or _DIGITS.fullmatch(value) is None:
        raise ValueError("not a positive integer")
    number = int(value)  # ValueError above 4300 digits becomes a validation error
    if not 1 <= number <= MAX_UPLOAD_BYTES_CEILING:
        raise ValueError("outside 1 to the ceiling")
    return number


class Settings(BaseSettings):
    """Process configuration, from the environment only (no ``.env`` file, no secrets dir).

    Attributes:
        database_url: URL of the PostgreSQL database (psycopg 3 driver).
        max_upload_bytes: Maximum size of an import file, in bytes (RN-41).
    """

    # The default is not validated: it is a trusted int, while the validator reads text.
    model_config = SettingsConfigDict(frozen=True, extra="ignore", validate_default=False)

    database_url: Annotated[
        SecretStr, BeforeValidator(_required_text), Field(validation_alias=DATABASE_URL_VARIABLE)
    ]
    max_upload_bytes: Annotated[
        int,
        BeforeValidator(_positive_byte_count),
        Field(validation_alias=MAX_UPLOAD_BYTES_VARIABLE),
    ] = DEFAULT_MAX_UPLOAD_BYTES


def load_settings() -> Settings:
    """Read the configuration from the environment.

    Raises:
        InvalidSettingsError: A variable is missing or invalid; the message has one fixed
            text per variable, never the value received.
    """
    try:
        return Settings()
    except ValidationError as error:
        names = sorted({str(item["loc"][0]) for item in error.errors() if item["loc"]})
        messages = [_MESSAGES.get(name, f"{name} is invalid") for name in names]
        raise InvalidSettingsError("; ".join(messages) or "invalid configuration") from None
