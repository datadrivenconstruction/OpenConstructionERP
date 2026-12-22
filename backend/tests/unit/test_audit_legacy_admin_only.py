"""The legacy audit log has no tenant column, so only an admin may read it."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.audit_router import router
from app.core.permissions import register_core_permissions
from app.dependencies import get_current_user_id, get_current_user_payload, get_session

_USER = "00000000-0000-0000-0000-000000000001"
LEGACY_READS = ("/api/v1/audit", "/api/v1/audit/count", "/api/v1/audit/project/00000000-0000-0000-0000-0000000000aa")


def _app(role: str) -> FastAPI:
    register_core_permissions()
    app = FastAPI()
    app.include_router(router)

    async def _no_session():
        yield None

    app.dependency_overrides[get_session] = _no_session
    app.dependency_overrides[get_current_user_id] = lambda: _USER
    app.dependency_overrides[get_current_user_payload] = lambda: {"sub": _USER, "role": role, "permissions": []}
    return app


@pytest.mark.asyncio
@pytest.mark.parametrize("path", LEGACY_READS)
@pytest.mark.parametrize("role", ["manager", "editor", "viewer"])
async def test_legacy_audit_reads_refuse_non_admins(path: str, role: str) -> None:
    async with AsyncClient(transport=ASGITransport(app=_app(role)), base_url="http://t") as client:
        resp = await client.get(path)
    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_manager_with_audit_view_in_token_is_still_refused() -> None:
    app = _app("manager")
    app.dependency_overrides[get_current_user_payload] = lambda: {
        "sub": _USER,
        "role": "manager",
        "permissions": ["audit.view"],
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        resp = await client.get("/api/v1/audit/project/00000000-0000-0000-0000-0000000000aa")
    assert resp.status_code == 403
