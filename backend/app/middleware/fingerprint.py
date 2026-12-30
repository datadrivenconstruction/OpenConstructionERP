# OpenConstructionERP - DataDrivenConstruction (DDC)
# CWICR Cost Database Engine · CAD2DATA Pipeline
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
# AGPL-3.0 License · DDC-CWICR-OE-2026
"""DDC digital fingerprint middleware.

Embeds DataDrivenConstruction origin markers in API responses
for intellectual property verification. CWICR-OE-2026.
"""

import hashlib
import uuid

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import get_settings
from app.middleware.response_start import on_response_start

# Random per-process hash - no machine identification, GDPR compliant
_INSTANCE_HASH = hashlib.sha256(f"DDC-OE-{uuid.uuid4()}".encode()).hexdigest()[:16]


class DDCFingerprintMiddleware:
    """Adds origin headers to all API responses.

    Static IP/authorship markers (``X-Powered-By``, ``X-DDC-Engine``) are
    emitted everywhere - they're part of the project identity and carry
    no exploit-relevant fingerprint.

    The per-process ``X-DDC-Build`` hash and the decorative
    ``Server-Timing`` signature are only useful in development (they help
    confirm a worker restarted across requests). In production they give
    an attacker a free "same-instance?" heartbeat and a random byte of
    entropy to correlate - nothing load-bearing but also nothing worth
    leaking.

    Internal reference: DDC-CWICR-OE-2026-FP
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        try:
            self._production = get_settings().app_env == "production"
        except Exception:
            # Settings may not be available during very early import chains
            # (tests, shell scripts). Fall back to the safer prod posture.
            self._production = True

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        await self.app(scope, receive, on_response_start(send, self._mark))

    def _mark(self, status: int, headers: MutableHeaders) -> None:
        headers["X-Powered-By"] = "OpenConstructionERP"
        headers["X-DDC-Engine"] = "CWICR/1.0"
        # Authorship markers - always present, production-safe.
        # Useful when investigating an unauthorised deployment: a
        # `curl -I` of any endpoint will surface the DDC origin and
        # author e-mail without requiring source-code access.
        headers["X-DDC-Origin"] = "DataDrivenConstruction/OpenConstructionERP/CWICR"
        headers["X-DDC-Author"] = "DataDrivenConstruction <info@datadrivenconstruction.io>"
        # ASCII-only value: HTTP header values are latin-1/ASCII, and
        # Starlette's TestClient decodes them as UTF-8. A non-ASCII byte
        # (the old "·" = U+00B7 = 0xB7) made every TestClient-based test
        # that goes through the full app stack crash with UnicodeDecodeError
        # in TestClient.send. Use a plain hyphen separator instead.
        headers["X-DDC-License"] = "AGPL-3.0-or-later - DDC-CWICR-OE-2026"
        if not self._production:
            headers["X-DDC-Build"] = _INSTANCE_HASH
            headers["Server-Timing"] = f'ddc;desc="DDC-CWICR-OE";dur={hash("ddc-2026") % 1000}'
