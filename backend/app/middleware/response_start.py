"""One hook for the middlewares that only look at the start of a response.

Written against plain ASGI: ``BaseHTTPMiddleware`` runs the rest of the
application in a second task and passes every message through a queue, and it
does so once per layer for every request.

A plain layer shares its context with the application it wraps. The isolation
that second task gave is kept by ``AcceptLanguageMiddleware``, outside them all.
"""

from __future__ import annotations

from collections.abc import Callable

from starlette.datastructures import MutableHeaders
from starlette.types import Message, Send


def on_response_start(send: Send, edit: Callable[[int, MutableHeaders], None]) -> Send:
    """Wrap ``send`` so ``edit(status, headers)`` runs once, before the head goes out."""

    async def send_edited(message: Message) -> None:
        if message["type"] == "http.response.start":
            message.setdefault("headers", [])
            edit(message["status"], MutableHeaders(scope=message))
        await send(message)

    return send_edited
