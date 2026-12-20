# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""GET /bbs/from-drawing: bar-mark suggestions from a drawing's text, project access checked."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

import app.modules.rebar_schedule.router as rebar_router_mod
from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.dwg_takeoff import service as dwg_service

pytestmark = pytest.mark.asyncio

BASE = "/v1/rebar-schedule"
PROJECT = uuid.uuid4()
DRAWING = uuid.uuid4()
ENTITIES = [
    {"type": "TEXT", "text": "12 T16-200", "layer": "S-REINF", "start": [1.0, 2.0]},
    {"type": "TEXT", "text": "5 Ø12 L=3400", "layer": "S-REINF", "start": [3.0, 4.0]},
    {"type": "TEXT", "text": "LEVEL 1", "layer": "A-ANNO"},
    {"type": "LINE", "layer": "S-REINF"},
]


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(rebar_router_mod.router, prefix=BASE)

    async def _session():
        yield None

    async def _uid() -> str:
        return str(uuid.uuid4())

    async def _payload() -> dict:
        return {"sub": "u", "role": "admin", "permissions": []}

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user_id] = _uid
    app.dependency_overrides[get_current_user_payload] = _payload
    return app


@pytest.fixture
def checked(monkeypatch) -> list[uuid.UUID]:
    seen: list[uuid.UUID] = []

    async def _get_drawing(self, drawing_id):
        if drawing_id != DRAWING:
            raise HTTPException(status_code=404, detail="Drawing not found")
        return SimpleNamespace(id=DRAWING, project_id=PROJECT)

    async def _get_entities(self, drawing_id, **_):
        return ENTITIES

    async def _access(project_id, user_id, session):
        seen.append(project_id)

    monkeypatch.setattr(dwg_service.DwgTakeoffService, "get_drawing", _get_drawing)
    monkeypatch.setattr(dwg_service.DwgTakeoffService, "get_entities", _get_entities)
    monkeypatch.setattr(rebar_router_mod, "verify_project_access", _access)
    return seen


async def _get(params: dict) -> tuple[int, dict]:
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://test") as client:
        r = await client.get(f"{BASE}/bbs/from-drawing/", params=params)
    return r.status_code, r.json()


async def test_suggestions_from_drawing_text(checked) -> None:
    code, body = await _get({"drawing_id": str(DRAWING)})
    assert code == 200
    assert checked == [PROJECT]
    assert body["texts_read"] == 3
    by_text = {s["text"]: s for s in body["items"]}
    assert set(by_text) == {"12 T16-200", "5 Ø12 L=3400"}
    bar = by_text["5 Ø12 L=3400"]
    assert (bar["count"], bar["diameter_mm"], bar["length_mm"], bar["weight_kg"]) == (5, "12", "3400", "15.111")
    assert 0 < bar["confidence"] <= 1
    assert by_text["12 T16-200"]["spacing_mm"] == "200"


async def test_unknown_drawing_is_404(checked) -> None:
    code, _ = await _get({"drawing_id": str(uuid.uuid4())})
    assert code == 404
    assert checked == []
