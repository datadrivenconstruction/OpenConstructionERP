"""Names the platform version on every response."""

from __future__ import annotations

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Receive, Scope, Send

from app.middleware.response_start import on_response_start


class APIVersionMiddleware:
    """Add X-API-Version response header to every API response."""

    def __init__(self, app: ASGIApp, *, version: str) -> None:
        self.app = app
        self._version = version

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        await self.app(scope, receive, on_response_start(send, self._name_version))

    def _name_version(self, status: int, headers: MutableHeaders) -> None:
        headers["X-API-Version"] = self._version
