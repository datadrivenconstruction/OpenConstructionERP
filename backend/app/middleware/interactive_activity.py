"""Tell the heavy-load slot when a person is uploading or parsing a file.

An upload request is the activity signal: while one is in flight,
:mod:`app.core.heavy_work` makes a pack import or index build wait, so the
upload and its parse get the CPU and memory first on a small server.
"""

from __future__ import annotations

from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.heavy_work import interactive_request
from app.middleware.demo_uploads import is_upload_request


class InteractiveActivityMiddleware:
    """Mark every file-upload HTTP request as interactive for its whole duration."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not is_upload_request(scope):
            await self.app(scope, receive, send)
            return
        with interactive_request():
            await self.app(scope, receive, send)
