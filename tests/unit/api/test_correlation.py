"""Tests of `CorrelationIdMiddleware` on a bare ASGI app (RN-42)."""

import asyncio
from collections.abc import MutableMapping
from typing import Any

import pytest
import structlog

from conciliacao.api.correlation import CorrelationIdMiddleware


class _ExplodedMidResponseError(Exception):
    pass


async def _starts_then_fails(scope: Any, receive: Any, send: Any) -> None:
    await send({"type": "http.response.start", "status": 200, "headers": []})
    raise _ExplodedMidResponseError


def test_rn42_error_after_the_response_started_is_logged_and_propagated() -> None:
    # Arrange: once the response started, a 500 can no longer be sent
    sent: list[MutableMapping[str, Any]] = []

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message)

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    scope = {"type": "http", "method": "GET", "path": "/", "headers": []}
    middleware = CorrelationIdMiddleware(_starts_then_fails)
    # Act
    with (
        structlog.testing.capture_logs() as logs,
        pytest.raises(_ExplodedMidResponseError),
    ):
        asyncio.run(middleware(scope, receive, send))
    # Assert: only the original start was sent, with the correlation id; the error is logged
    (start,) = sent
    assert start["status"] == 200
    (header,) = [value for name, value in start["headers"] if name == b"x-correlation-id"]
    (error_log,) = [log for log in logs if log["event"] == "unhandled_error"]
    assert error_log["correlation_id"] == header.decode()
