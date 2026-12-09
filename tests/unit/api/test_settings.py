"""Tests of the process configuration `conciliacao.api.settings` (RN-41; ADR-0021).

`load_settings` reads only environment variables: ``DATABASE_URL`` (required, never shown)
and ``CONCILIACAO_MAX_UPLOAD_BYTES`` (size limit of the import files, RN-41; digits only,
at least 1, default 10 MiB). An invalid configuration fails with a fixed text per variable,
without the value received nor the Pydantic error chained.
"""

import pytest

from conciliacao.api.settings import (
    DEFAULT_MAX_UPLOAD_BYTES,
    MAX_UPLOAD_BYTES_CEILING,
    InvalidSettingsError,
    load_settings,
)
from conciliacao.infrastructure.csv.batch_reader import DEFAULT_MAX_BYTES, MAX_ALLOWED_BYTES

PASSWORD = "s3cr3t-Pa55w0rd"  # noqa: S105 - fictitious, only checked for absence
URL = f"postgresql+psycopg://app_user:{PASSWORD}@db.internal:5432/conciliacao"
URL_MESSAGE = "DATABASE_URL is not set"
SIZE_MESSAGE = "CONCILIACAO_MAX_UPLOAD_BYTES must be a positive integer number of bytes"


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("CONCILIACAO_MAX_UPLOAD_BYTES", raising=False)


def test_rn41_max_upload_bytes_defaults_to_10_mib(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", URL)
    # Act
    settings = load_settings()
    # Assert
    assert settings.max_upload_bytes == 10_485_760  # 10 * 1024 * 1024


def test_rn41_default_max_upload_bytes_is_the_csv_reader_default() -> None:
    # Assert: the literal of the api layer (which cannot import the reader) matches the reader
    assert DEFAULT_MAX_UPLOAD_BYTES == DEFAULT_MAX_BYTES == 10_485_760


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param("1", 1, id="minimum"),
        pytest.param("20971520", 20_971_520, id="20-mib"),
        pytest.param("0100", 100, id="leading-zero"),
        pytest.param("104857600", 104_857_600, id="ceiling-100-mib"),
    ],
)
def test_rn41_max_upload_bytes_is_read_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: int
) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("CONCILIACAO_MAX_UPLOAD_BYTES", value)
    # Act
    settings = load_settings()
    # Assert
    assert settings.max_upload_bytes == expected


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("0", id="zero"),
        pytest.param("-1", id="negative"),
        pytest.param("abc", id="not-numeric"),
        pytest.param("", id="empty"),
        pytest.param("10.0", id="decimal-point"),
        pytest.param("1e6", id="scientific"),
        pytest.param("1_000", id="underscore"),
        pytest.param("+10", id="plus-sign"),
        pytest.param(" 10 ", id="spaces"),
        pytest.param(chr(0x661) + chr(0x660), id="non-ascii-digits"),  # Arabic-Indic "10"
        pytest.param("9" * 5000, id="above-int-string-limit"),
        pytest.param("104857601", id="one-above-the-ceiling"),
        pytest.param("1073741824", id="1-gib"),
    ],
)
def test_rn41_invalid_max_upload_bytes_fails_with_a_fixed_message(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("CONCILIACAO_MAX_UPLOAD_BYTES", value)
    # Act
    with pytest.raises(InvalidSettingsError) as caught:
        load_settings()
    # Assert: fixed text, no value echoed, nothing chained
    message = str(caught.value)
    assert SIZE_MESSAGE in message
    assert URL_MESSAGE not in message
    assert PASSWORD not in message
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True


@pytest.mark.parametrize("value", ["abc", "-1"])
def test_rn41_invalid_max_upload_bytes_message_does_not_echo_the_value(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("CONCILIACAO_MAX_UPLOAD_BYTES", value)
    # Act
    with pytest.raises(InvalidSettingsError) as caught:
        load_settings()
    # Assert
    assert f"'{value}'" not in str(caught.value)
    assert "input_value" not in str(caught.value)


def test_database_url_absent_fails_with_a_clear_message() -> None:
    # Act (the autouse fixture removed DATABASE_URL)
    with pytest.raises(InvalidSettingsError, match=URL_MESSAGE) as caught:
        load_settings()
    # Assert: a RuntimeError, so `main` keeps failing the start as before
    assert isinstance(caught.value, RuntimeError)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True


@pytest.mark.parametrize("value", [pytest.param("", id="empty"), pytest.param(" \t", id="blank")])
def test_database_url_blank_fails_with_a_clear_message(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", value)
    # Act
    with pytest.raises(InvalidSettingsError, match=URL_MESSAGE) as caught:
        load_settings()
    # Assert: a RuntimeError, so `main` keeps failing the start as before
    assert isinstance(caught.value, RuntimeError)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True


def test_database_url_error_never_contains_the_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange: a URL with a password is set, but the configuration fails for another variable
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("CONCILIACAO_MAX_UPLOAD_BYTES", "0")
    # Act
    with pytest.raises(InvalidSettingsError) as caught:
        load_settings()
    # Assert: neither the message nor its representation carries the URL or the password
    assert PASSWORD not in str(caught.value)
    assert PASSWORD not in repr(caught.value)
    assert "db.internal" not in str(caught.value)


def test_both_variables_invalid_report_both_fixed_messages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    monkeypatch.setenv("CONCILIACAO_MAX_UPLOAD_BYTES", "abc")
    # Act
    with pytest.raises(InvalidSettingsError) as caught:
        load_settings()
    # Assert
    assert URL_MESSAGE in str(caught.value)
    assert SIZE_MESSAGE in str(caught.value)


def test_database_url_is_trimmed_and_kept_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", f"  {URL}\n")
    # Act
    settings = load_settings()
    # Assert: the value is available on purpose only; repr and str never show it
    assert settings.database_url.get_secret_value() == URL
    assert PASSWORD not in repr(settings)
    assert PASSWORD not in str(settings)


def test_settings_are_immutable(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", URL)
    settings = load_settings()
    # Act / Assert
    with pytest.raises(ValueError, match="frozen"):
        settings.max_upload_bytes = 1  # type: ignore[misc]


def test_rn41_ceiling_is_100_mib_and_the_same_as_the_app_ceiling() -> None:
    # Assert: the literal of the api layer matches the one create_app checks
    assert MAX_UPLOAD_BYTES_CEILING == MAX_ALLOWED_BYTES == 104_857_600  # 100 * 1024 * 1024


def test_rn41_ceiling_message_does_not_echo_the_value(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("CONCILIACAO_MAX_UPLOAD_BYTES", "987654321")
    # Act
    with pytest.raises(InvalidSettingsError) as caught:
        load_settings()
    # Assert
    assert "987654321" not in str(caught.value)
    assert "from 1 to 104857600" in str(caught.value)
