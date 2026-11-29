"""Correlation id per request and the boundary for unexpected errors (RN-31, RN-42).

`CorrelationIdMiddleware` is a pure ASGI middleware, so it also covers the responses of the
exception handlers:

- every request gets a **new** UUID4, whatever the client sends (a client value is never
  trusted nor echoed); it is put in the scope state, bound to the structlog context
  variables and returned in ``X-Correlation-ID`` on every response, errors and 500 included;
- each request is logged once (``request_finished``: method, path, status) without query
  string, headers or body, so the batch content is never logged;
- an exception no handler mapped is the only place with a broad ``except`` (RN-42): it is
  logged with the correlation id and answered as a generic 500 Problem Details, without
  stack trace or internals. The log keeps the exception type and the code locations of the
  traceback, but not the exception message, which may quote batch content (e.g. database
  errors carry the statement parameters).
"""

import traceback
import uuid

import structlog
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from conciliacao.api.errors import CORRELATION_ID_STATE, problem_response

CORRELATION_ID_HEADER = "X-Correlation-ID"

_logger = structlog.get_logger("conciliacao.api")


class CorrelationIdMiddleware:
    """Assign a fresh correlation id to each HTTP request and answer unexpected errors."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        correlation_id = str(uuid.uuid4())
        scope.setdefault("state", {})[CORRELATION_ID_STATE] = correlation_id
        status: list[int] = []

        async def send_with_correlation_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                status.append(message["status"])
                # Replaces any value set downstream: one header, always the server's id.
                MutableHeaders(scope=message)[CORRELATION_ID_HEADER] = correlation_id
            await send(message)

        with structlog.contextvars.bound_contextvars(correlation_id=correlation_id):
            try:
                await self._app(scope, receive, send_with_correlation_id)
            # The API boundary: the only broad capture, to log and answer 500 (RN-42).
            except Exception as error:
                _logger.error(
                    "unhandled_error",
                    correlation_id=correlation_id,
                    error_type=f"{type(error).__module__}.{type(error).__qualname__}",
                    traceback="".join(traceback.format_tb(error.__traceback__)),
                )
                if status:
                    raise  # the response already started; nothing else can be sent
                response = problem_response(500, "an unexpected error occurred", correlation_id)
                await response(scope, receive, send_with_correlation_id)
            finally:
                _logger.info(
                    "request_finished",
                    correlation_id=correlation_id,
                    method=scope["method"],
                    path=scope["path"],
                    status_code=status[0] if status else None,
                )
