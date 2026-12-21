"""Refreshing quantity links persists the stale flag, so a viewer may not call it."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI

from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.boq.router import router as boq_router


def _app(role: str, perms: list[str]) -> FastAPI:
    app = FastAPI()
    app.include_router(boq_router, prefix="/v1/boq")
    user = str(uuid.uuid4())

    async def _sess() -> AsyncIterator[None]:
        yield None

    app.dependency_overrides[get_session] = _sess
    app.dependency_overrides[get_current_user_id] = lambda: user
    app.dependency_overrides[get_current_user_payload] = lambda: {"sub": user, "role": role, "permissions": perms}
    return app


@pytest.mark.asyncio
async def test_viewer_cannot_refresh_quantity_links() -> None:
    transport = httpx.ASGITransport(app=_app("viewer", ["boq.read"]), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        resp = await client.post(f"/v1/boq/boqs/{uuid.uuid4()}/quantity-links/refresh/")
    assert resp.status_code == 403, resp.text
