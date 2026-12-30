"""The header middlewares are plain ASGI and still behave as one stack."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextvars import ContextVar
from typing import Any

import pytest
from fastapi import BackgroundTasks, FastAPI
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, StreamingResponse

from app.core.audit_log import get_audit_context
from app.middleware.accept_language import AcceptLanguageMiddleware
from app.middleware.actor_context import ActorContextMiddleware
from app.middleware.api_version import APIVersionMiddleware
from app.middleware.fingerprint import DDCFingerprintMiddleware
from app.middleware.request_id import RequestIDMiddleware, get_request_id
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.middleware.slow_request_logger import SlowRequestLoggerMiddleware

_PLAIN = (
    APIVersionMiddleware,
    DDCFingerprintMiddleware,
    SecurityHeadersMiddleware,
    ActorContextMiddleware,
    RequestIDMiddleware,
    SlowRequestLoggerMiddleware,
)

_handler_value: ContextVar[str] = ContextVar("handler_value", default="unset")


def _app(seen: dict[str, Any]) -> FastAPI:
    app = FastAPI()

    @app.get("/ids")
    async def ids(tasks: BackgroundTasks) -> JSONResponse:
        _handler_value.set("one user's value")
        context = get_audit_context()
        tasks.add_task(lambda: seen.update(after=get_request_id()))
        return JSONResponse(
            {"id": get_request_id(), "audit": context.request_id if context else None},
            headers={"X-Frame-Options": "DENY"},
            background=tasks,
        )

    @app.get("/stream")
    async def stream() -> StreamingResponse:
        async def rows() -> AsyncIterator[str]:
            for _ in range(3):
                await asyncio.sleep(0)
                yield f"{get_request_id()};"

        return StreamingResponse(rows(), media_type="text/plain")

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("boom")

    app.add_middleware(APIVersionMiddleware, version="9.9.9")
    for layer in _PLAIN[1:]:
        app.add_middleware(layer)
    app.add_middleware(AcceptLanguageMiddleware)
    return app


async def _call(app: Any, path: str) -> tuple[list[dict[str, Any]], set[str]]:
    """Send one request and note the handler's value as the server's ``send`` sees it."""
    sent: list[dict[str, Any]] = []
    values: set[str] = set()
    asked = False

    async def receive() -> dict[str, Any]:
        nonlocal asked
        if not asked:
            asked = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()
        raise AssertionError

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)
        values.add(_handler_value.get())

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(b"host", b"test"), (b"x-request-id", b"abcdef0123456789")],
        "client": ("127.0.0.1", 1),
        "server": ("test", 443),
    }
    await app(scope, receive, send)
    return sent, values


def _head(sent: list[dict[str, Any]]) -> dict[str, str]:
    raw = [(k.decode(), v.decode()) for k, v in sent[0]["headers"]]
    assert len({k for k, _ in raw}) == len(raw), "no header is written twice"
    return dict(raw)


def _body(sent: list[dict[str, Any]]) -> bytes:
    return b"".join(m.get("body", b"") for m in sent[1:])


def test_every_layer_writes_its_headers_and_the_request_keeps_its_id() -> None:
    seen: dict[str, Any] = {}
    sent, _ = asyncio.run(_call(_app(seen), "/ids"))
    head = _head(sent)
    assert _body(sent) == b'{"id":"abcdef0123456789","audit":"abcdef0123456789"}'
    assert head["x-request-id"] == "abcdef0123456789"
    assert head["x-api-version"] == "9.9.9"
    assert head["x-ddc-engine"] == "CWICR/1.0"
    assert head["x-response-time"].endswith("s")
    assert head["content-language"] == "en"
    assert head["strict-transport-security"].startswith("max-age=")
    assert head["x-frame-options"] == "DENY", "a header the handler set is kept"
    assert seen == {"after": "abcdef0123456789"}


def test_a_streamed_body_keeps_the_request_id() -> None:
    sent, _ = asyncio.run(_call(_app({}), "/stream"))
    assert _body(sent) == b"abcdef0123456789;" * 3


def test_an_error_travels_through_and_the_id_is_reset() -> None:
    async def go() -> None:
        with pytest.raises(RuntimeError, match="boom"):
            await _call(_app({}), "/boom")
        assert get_request_id() is None
        assert get_audit_context() is None

    asyncio.run(go())


def test_a_value_set_by_a_handler_never_reaches_the_server() -> None:
    # The server starts a pipelined request, and resumes reading, from the
    # context send runs in. A tenant or caller seen there would outlive its user.
    _, values = asyncio.run(_call(_app({}), "/ids"))
    assert values == {"unset"}


def test_a_slow_request_is_logged_with_its_status(caplog: pytest.LogCaptureFixture) -> None:
    app = _app({})
    app.add_middleware(SlowRequestLoggerMiddleware, threshold_seconds=-1)
    with caplog.at_level(logging.WARNING):
        asyncio.run(_call(app, "/nowhere"))
    assert "GET /nowhere" in caplog.text
    assert "(status 404)" in caplog.text


def test_the_application_has_one_isolating_layer_outside_the_plain_ones() -> None:
    from app.main import create_app

    # user_middleware lists the outermost layer first.
    stack = [entry.cls for entry in create_app().user_middleware]
    assert [cls for cls in stack if issubclass(cls, BaseHTTPMiddleware)] == [AcceptLanguageMiddleware]
    assert all(stack.index(cls) > stack.index(AcceptLanguageMiddleware) for cls in _PLAIN)
