"""Sanitized error messages for API clients and SSE events."""

from __future__ import annotations

import logging
import uuid

logger = logging.getLogger("ai-local-bench.errors")

_FRIENDLY = (
    (PermissionError, "permission denied"),
    (TimeoutError, "operation timed out"),
    (OSError, "local resource unavailable"),
    (ValueError, "invalid request"),
)


def safe_message(exc: BaseException, context: str = "Operation") -> str:
    """Log full diagnostics under a correlation id and return a safe message."""
    reference = uuid.uuid4().hex[:12]
    logger.error("%s failed [ref=%s]: %s", context, reference, exc, exc_info=True)
    for error_type, description in _FRIENDLY:
        if isinstance(exc, error_type):
            return f"{context} failed: {description}. Reference: {reference}."
    return f"{context} failed. Reference: {reference}."
