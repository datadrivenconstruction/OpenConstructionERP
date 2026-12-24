# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠uvicorn's log lines do not carry a credential from a URL.

The realtime sockets took the access token as ``?token=``, and uvicorn wrote
it twice: on the WebSocket ``[accepted]`` line (``uvicorn.error``, logged even
with the access log off, which is how the desktop CLI runs) and in the access
log. The sockets no longer put it there, but the calendar feed, the portal
link and a browser still running the previous frontend do, so both lines are
masked.

Tested through ``configure_logging`` and uvicorn's own formatter, because the
access formatter unpacks the record's arguments as a fixed tuple: a filter
that got the shape wrong would not leak the token, it would break every
access line, and only formatting a real record shows the difference.
"""

from __future__ import annotations

import io
import logging

import pytest

TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJl"


@pytest.fixture
def configured() -> None:
    from app.config import get_settings
    from app.main import configure_logging

    configure_logging(get_settings())


def _capture(logger_name: str, formatter: logging.Formatter) -> tuple[logging.Logger, io.StringIO, logging.Handler]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(formatter)
    logger = logging.getLogger(logger_name)
    logger.addHandler(handler)
    return logger, stream, handler


def test_the_access_line_is_masked_and_still_formats(configured: None) -> None:
    from uvicorn.logging import AccessFormatter

    logger, stream, handler = _capture(
        "uvicorn.access",
        AccessFormatter(fmt='%(client_addr)s - "%(request_line)s" %(status_code)s', use_colors=False),
    )
    try:
        logger.setLevel(logging.INFO)
        logger.info(
            '%s - "%s %s HTTP/%s" %d',
            "127.0.0.1:5000",
            "GET",
            f"/api/v1/integrations/calendar/p.ics/?token={TOKEN}&x=1",
            "1.1",
            200,
        )
    finally:
        logger.removeHandler(handler)
    line = stream.getvalue()
    assert TOKEN not in line
    assert "token=[redacted]&x=1" in line
    assert " 200" in line


def test_the_websocket_accepted_line_is_masked(configured: None) -> None:
    logger, stream, handler = _capture("uvicorn.error", logging.Formatter("%(message)s"))
    try:
        logger.setLevel(logging.INFO)
        logger.info(
            '%s - "WebSocket %s" [accepted]',
            "127.0.0.1:5000",
            f"/api/v1/notifications/ws/?token={TOKEN}",
        )
    finally:
        logger.removeHandler(handler)
    line = stream.getvalue()
    assert TOKEN not in line
    assert "/api/v1/notifications/ws/?token=[redacted]" in line


def test_a_query_without_a_credential_is_left_alone() -> None:
    from app.core.log_redaction import redact_secret_query

    assert redact_secret_query("/api/v1/items/?page=2&tokenizer=x") == "/api/v1/items/?page=2&tokenizer=x"
    assert redact_secret_query("/p?access_token=abc") == "/p?access_token=[redacted]"


LINK_TOKEN = "0123456789abcdef" * 4


def test_a_field_link_is_masked_in_the_access_line(configured: None) -> None:
    from uvicorn.logging import AccessFormatter

    logger, stream, handler = _capture(
        "uvicorn.access",
        AccessFormatter(fmt='%(client_addr)s - "%(request_line)s" %(status_code)s', use_colors=False),
    )
    try:
        logger.setLevel(logging.INFO)
        for path in (f"/field/{LINK_TOKEN}?setup=1", f"/field/{LINK_TOKEN}"):
            logger.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:5000", "GET", path, "1.1", 200)
    finally:
        logger.removeHandler(handler)
    assert LINK_TOKEN not in stream.getvalue()
    assert "/field/[redacted]?setup=1" in stream.getvalue()


async def test_a_field_link_is_masked_in_the_slow_request_line(caplog: pytest.LogCaptureFixture) -> None:
    from httpx import ASGITransport, AsyncClient
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route

    from app.middleware.slow_request_logger import SlowRequestLoggerMiddleware

    app = Starlette(routes=[Route("/field/{token}", lambda request: PlainTextResponse("ok"))])
    app.add_middleware(SlowRequestLoggerMiddleware, threshold_seconds=-1)
    with caplog.at_level(logging.WARNING, logger="slow_requests"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get(f"/field/{LINK_TOKEN}")).status_code == 200
    assert "Slow request: GET /field/[redacted]" in caplog.text
    assert LINK_TOKEN not in caplog.text


async def test_a_field_link_is_masked_when_the_page_fails(caplog: pytest.LogCaptureFixture) -> None:
    from httpx import ASGITransport, AsyncClient
    from starlette.requests import Request
    from starlette.routing import Route

    from app.main import create_app

    def fail(request: Request) -> None:
        raise RuntimeError("page failed")

    app = create_app()
    app.router.routes.insert(0, Route("/field/{token}", fail))
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    with caplog.at_level(logging.INFO):
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get(f"/field/{LINK_TOKEN}")).status_code == 500
    ours = [r.getMessage() for r in caplog.records if r.name.startswith("app.")]
    assert any("Unhandled exception on GET /field/[redacted]" in line for line in ours)
    assert not any(LINK_TOKEN in line for line in ours)


async def test_a_field_link_is_masked_in_a_browser_error_report(caplog: pytest.LogCaptureFixture) -> None:
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from app.modules.client_errors.router import router

    app = FastAPI()
    app.include_router(router)
    url = f"https://erp.example.com/field/{LINK_TOKEN}?setup=1"
    report = {
        "timestamp": "2026-01-01T00:00:00Z",
        "error_id": "err_001",
        "message": f"failed at {url}",
        "stack_lines": [f"at render ({url}:1:2)"],
        "path": f"/field/{LINK_TOKEN}",
    }
    with caplog.at_level(logging.WARNING):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.post("/", json=report)).status_code == 202
    (record,) = [r for r in caplog.records if "client_error" in r.getMessage()]
    assert "path=/field/[redacted]" in record.getMessage()
    assert LINK_TOKEN not in str(record.__dict__)


def test_ordinary_field_paths_are_left_alone() -> None:
    from app.core.log_redaction import redact_url

    for path in ("/field", "/field/", "/field-time/week", "/api/v1/field-diary/invitations/", "/field/sw.js"):
        assert redact_url(path) == path
    assert redact_url(f"/login?next=%2Ffield%2F{LINK_TOKEN}") == "/login?next=%2Ffield%2F[redacted]"


def test_the_shipped_nginx_log_masks_a_field_link() -> None:
    import re
    from pathlib import Path

    conf = (Path(__file__).resolve().parents[3] / "deploy" / "docker" / "nginx.conf").read_text(encoding="utf-8")
    log_format = re.search(r"log_format masked (.*?);\n", conf, re.S)
    assert log_format and re.search(r"^\s+access_log \S+ masked;", conf, re.M)
    assert not re.search(r"\$(request|request_uri|http_referer)\b", log_format.group(1))

    maps = re.findall(r"^map \$(\w+) \$(\w+) \{(.*?)^\}", conf, re.S | re.M)
    assert {source for source, _, _ in maps} == {"request_uri", "http_referer"}
    for _, target, body in maps:
        assert f"${target}" in log_format.group(1)
        pattern, value = re.search(r'"~(.*?)" "(.*?)";', body).groups()
        hit = re.match(pattern.replace("(?<", "(?P<"), f"/field/{LINK_TOKEN}?setup=1")
        assert hit is not None
        assert re.sub(r"\$(\w+)", lambda m, hit=hit: hit[m.group(1)], value) == "/field/[redacted]?setup=1"
