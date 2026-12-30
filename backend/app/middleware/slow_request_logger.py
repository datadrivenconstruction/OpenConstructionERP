# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Middleware to log slow API requests.

Logs a warning for any request that exceeds a configurable threshold
(default 500ms). Useful for identifying performance bottlenecks without
external APM tooling.
"""

import logging
import time

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.log_redaction import redact_url
from app.middleware.response_start import on_response_start

logger = logging.getLogger("slow_requests")

# Default threshold in seconds (500ms)
_DEFAULT_THRESHOLD_SECONDS = 0.5

# Probes and the client-error beacon are not user-facing work; logging them as slow is noise.
_UNLOGGED_PATHS = frozenset({"/api/health", "/api/v1/client-errors"})


class SlowRequestLoggerMiddleware:
    """Log requests that exceed a duration threshold.

    Args:
        app: The ASGI application.
        threshold_seconds: Minimum duration (in seconds) to trigger a log
            warning. Defaults to 0.5 (500ms).
    """

    def __init__(self, app: ASGIApp, threshold_seconds: float = _DEFAULT_THRESHOLD_SECONDS) -> None:
        self.app = app
        self.threshold_seconds = threshold_seconds

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start = time.monotonic()

        def report(status: int, headers: MutableHeaders) -> None:
            duration = time.monotonic() - start
            if duration > self.threshold_seconds:
                request = Request(scope)
                if request.url.path.rstrip("/") not in _UNLOGGED_PATHS:
                    logger.warning(
                        "Slow request: %s %s took %.2fs (status %s)",
                        request.method,
                        redact_url(request.url.path),
                        duration,
                        status,
                    )

            # Always add timing header for developer convenience
            headers["X-Response-Time"] = f"{duration:.3f}s"

        await self.app(scope, receive, on_response_start(send, report))
