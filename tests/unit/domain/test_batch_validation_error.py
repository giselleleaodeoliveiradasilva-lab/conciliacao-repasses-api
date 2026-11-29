"""Tests for the aggregated batch validation error (RN-41, RN-42).

Rules: RN-41 (every problem of a file is reported together, with line, field and message),
RN-42 (typed error derived from `DomainError`).
"""

import copy
import dataclasses
import pickle
from collections.abc import Callable

import pytest

from conciliacao.domain.errors import BatchValidationError, BatchValidationIssue, DomainError


def test_rn42_batch_validation_error_is_a_domain_error() -> None:
    # Act
    error = BatchValidationError([BatchValidationIssue(2, "net_amount", "must be > 0")])
    # Assert
    assert isinstance(error, DomainError)


def test_rn41_batch_validation_error_keeps_every_issue_in_order_as_a_tuple() -> None:
    # Arrange
    first = BatchValidationIssue(None, None, "file is empty")
    second = BatchValidationIssue(3, "currency", "must be 3 uppercase letters")
    # Act
    error = BatchValidationError([first, second])
    # Assert
    assert error.issues == (first, second)


@pytest.mark.parametrize(
    "duplicate",
    [
        pytest.param(copy.copy, id="copy"),
        pytest.param(copy.deepcopy, id="deepcopy"),
        pytest.param(lambda error: pickle.loads(pickle.dumps(error)), id="pickle"),  # noqa: S301
    ],
)
def test_rn41_batch_validation_error_keeps_issues_and_message_when_copied_or_pickled(
    duplicate: Callable[[BatchValidationError], BatchValidationError],
) -> None:
    # Arrange
    issues = (
        BatchValidationIssue(2, "net_amount", "must be > 0"),
        BatchValidationIssue(None, None, "file is empty"),
    )
    error = BatchValidationError(issues)
    # Act
    duplicated = duplicate(error)
    # Assert
    assert type(duplicated) is BatchValidationError
    assert duplicated.issues == issues
    assert str(duplicated) == str(error)


def test_rn41_batch_validation_error_issues_cannot_be_replaced() -> None:
    # Arrange
    error = BatchValidationError([BatchValidationIssue(1, None, "unknown column")])
    # Act / Assert
    with pytest.raises(AttributeError):
        error.issues = ()  # type: ignore[misc]


def test_rn41_batch_validation_issue_is_immutable() -> None:
    # Arrange
    issue = BatchValidationIssue(2, "net_amount", "must be > 0")
    # Act / Assert
    with pytest.raises(dataclasses.FrozenInstanceError):
        issue.line = 3  # type: ignore[misc]


def test_rn41_batch_validation_error_requires_at_least_one_issue() -> None:
    # Act / Assert
    with pytest.raises(ValueError, match="at least one issue"):
        BatchValidationError([])


def test_rn41_batch_validation_error_message_has_count_line_field_and_reason() -> None:
    # Arrange
    issues = [
        BatchValidationIssue(2, "net_amount", "must be > 0"),
        BatchValidationIssue(None, None, "file is empty"),
    ]
    # Act
    message = str(BatchValidationError(issues))
    # Assert
    assert message == (
        "batch has 2 validation issue(s): line 2, field net_amount: must be > 0; file is empty"
    )


def test_rn41_batch_validation_error_message_lists_at_most_20_issues_but_keeps_all() -> None:
    # Arrange: 21 issues on lines 2..22
    issues = [BatchValidationIssue(line, None, "bad") for line in range(2, 23)]
    # Act
    error = BatchValidationError(issues)
    # Assert: the 21st (line 22) is only counted in the message, but kept in `issues`
    assert len(error.issues) == 21
    assert str(error).endswith("line 21: bad; ... and 1 more")
    assert "line 22" not in str(error)
