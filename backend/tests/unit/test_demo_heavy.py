"""Heavy features (3D, CAD/model conversion) are refused on the hosted demo."""

from __future__ import annotations

import importlib

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.core.demo_heavy import DEMO_HEAVY_ERROR, demo_heavy_disabled, require_heavy_allowed


@pytest.mark.parametrize(
    ("demo", "heavy", "expected"),
    [("", "", False), ("", "1", False), ("true", "", True), ("1", "0", True), ("true", "1", False)],
)
def test_flag_matrix(monkeypatch: pytest.MonkeyPatch, demo: str, heavy: str, expected: bool) -> None:
    monkeypatch.setenv("OE_DEMO_MODE", demo)
    monkeypatch.setenv("OE_DEMO_HEAVY", heavy)
    assert demo_heavy_disabled() is expected


def _client() -> TestClient:
    app = FastAPI()

    @app.post("/convert", dependencies=[Depends(require_heavy_allowed)])
    def convert() -> dict:
        return {"ok": True}

    return TestClient(app)


def test_refused_on_demo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OE_DEMO_MODE", "true")
    monkeypatch.delenv("OE_DEMO_HEAVY", raising=False)
    res = _client().post("/convert")
    assert res.status_code == 403
    assert res.json()["detail"]["error"] == DEMO_HEAVY_ERROR
    assert "/download" in res.json()["detail"]["message"]


def test_allowed_off_demo_and_with_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OE_DEMO_MODE", raising=False)
    assert _client().post("/convert").status_code == 200
    monkeypatch.setenv("OE_DEMO_MODE", "true")
    monkeypatch.setenv("OE_DEMO_HEAVY", "1")
    assert _client().post("/convert").status_code == 200


@pytest.mark.parametrize(
    ("module", "path"),
    [
        ("app.modules.bim_hub.router", "/upload/"),
        ("app.modules.bim_hub.router", "/upload-cad/"),
        ("app.modules.bim_hub.router", "/models/from-document/"),
        ("app.modules.bim_hub.router", "/{model_id}/retry/"),
        ("app.modules.geo_hub.router", "/tilesets/generate/"),
        ("app.modules.pointcloud.router", "/scans/{scan_id}/ingest/complete"),
        ("app.modules.takeoff.router", "/cad-extract/"),
        ("app.modules.dwg_takeoff.router", "/drawings/upload/"),
    ],
)
def test_heavy_routes_carry_the_guard(module: str, path: str) -> None:
    router = importlib.import_module(module).router
    route = next(r for r in router.routes if getattr(r, "path", None) == path and "POST" in r.methods)
    assert any(d.dependency is require_heavy_allowed for d in route.dependencies)
