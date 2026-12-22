"""Pulling payments books them on every project's invoices, so only an admin may start it."""

from __future__ import annotations

import uuid

import httpx
import pytest
from fastapi import FastAPI

from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.accounting_sync.permissions import register_accounting_sync_permissions
from app.modules.accounting_sync.router import router

_USER = str(uuid.uuid4())


def _client(role: str) -> httpx.AsyncClient:
    register_accounting_sync_permissions()
    app = FastAPI()
    app.include_router(router, prefix="/v1/accounting")

    async def _no_session():
        yield None

    app.dependency_overrides[get_session] = _no_session
    app.dependency_overrides[get_current_user_id] = lambda: _USER
    app.dependency_overrides[get_current_user_payload] = lambda: {"sub": _USER, "role": role, "permissions": []}
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["manager", "editor"])
async def test_non_admin_cannot_pull_payments(role: str) -> None:
    async with _client(role) as client:
        resp = await client.post(f"/v1/accounting/connections/{uuid.uuid4()}/pull-payments")
    assert resp.status_code == 403, resp.text


def test_pull_payments_route_asks_for_the_admin_permission() -> None:
    route = next(r for r in router.routes if r.path.endswith("/pull-payments"))
    gates = {getattr(d.dependency, "permission", "") for d in route.dependencies}
    assert gates == {"accounting_sync.admin"}
