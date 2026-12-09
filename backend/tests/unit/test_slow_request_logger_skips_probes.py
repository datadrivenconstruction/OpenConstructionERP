"""Health probes and the client-error beacon must not show up as slow requests."""

import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.middleware.slow_request_logger import SlowRequestLoggerMiddleware


@pytest.mark.parametrize(("path", "logged"), [("/api/health", 0), ("/api/v1/client-errors", 0), ("/api/v1/x", 1)])
def test_slow_request_logging_skips_probe_paths(path: str, logged: int, caplog: pytest.LogCaptureFixture) -> None:
    app = FastAPI()
    app.add_middleware(SlowRequestLoggerMiddleware, threshold_seconds=-1.0)
    for p in ("/api/health", "/api/v1/client-errors", "/api/v1/x"):
        app.get(p)(lambda: {"ok": True})
    with caplog.at_level(logging.WARNING, logger="slow_requests"):
        TestClient(app).get(path)
    assert len([r for r in caplog.records if r.name == "slow_requests"]) == logged
