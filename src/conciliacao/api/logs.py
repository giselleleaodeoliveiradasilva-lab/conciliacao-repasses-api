"""Structured logging (structlog) of the API process: one JSON object per line.

The correlation id comes from the structlog context variables bound per request
(`conciliacao.api.correlation`) and is also passed explicitly in the API's own events.
"""

import structlog


def configure_logging() -> None:
    """Render every event as JSON with level, UTC timestamp and context variables."""
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.JSONRenderer(),
        ]
    )
