"""Activity feed IDOR regression: the feed reads the audit log of every project."""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

pytestmark = pytest.mark.tenant_isolation


@pytest_asyncio.fixture(scope="module")
async def app_instance():
    from app.config import get_settings

    get_settings.cache_clear()

    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        from app.database import Base, engine

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield app


@pytest_asyncio.fixture(scope="module")
async def http_client(app_instance):
    transport = ASGITransport(app=app_instance)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def _user(client: AsyncClient, tenant: str) -> dict[str, str]:
    from sqlalchemy import update

    from app.database import async_session_factory
    from app.modules.users.models import User

    email = f"{tenant}-{uuid.uuid4().hex[:8]}@activity-idor.io"
    password = f"ActIdor{uuid.uuid4().hex[:6]}9"
    reg = await client.post(
        "/api/v1/users/auth/register",
        json={"email": email, "password": password, "full_name": f"Tenant {tenant}"},
    )
    assert reg.status_code in (200, 201), reg.text
    async with async_session_factory() as s:
        await s.execute(update(User).where(User.email == email.lower()).values(is_active=True))
        await s.commit()
    login = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


@pytest_asyncio.fixture(scope="module")
async def two_tenants(http_client):
    a = await _user(http_client, "a")
    b = await _user(http_client, "b")
    marker = f"SecretProject{uuid.uuid4().hex[:8]}"
    proj = await http_client.post(
        "/api/v1/projects/",
        json={"name": marker, "currency": "EUR"},
        headers=a,
    )
    assert proj.status_code == 201, proj.text
    from app.core.audit import audit_log
    from app.database import async_session_factory

    async with async_session_factory() as s:
        await audit_log(
            s,
            action="update",
            entity_type="boq",
            entity_id=str(uuid.uuid4()),
            details={"project_id": proj.json()["id"], "name": marker},
        )
        await s.commit()
    return {"a": a, "b": b, "project_id": proj.json()["id"], "marker": marker}


@pytest.mark.asyncio
async def test_outsider_cannot_read_foreign_project_feed(http_client, two_tenants):
    resp = await http_client.get(f"/api/v1/activity?project_id={two_tenants['project_id']}", headers=two_tenants["b"])
    assert resp.status_code == 404, resp.text

    own = await http_client.get(f"/api/v1/activity?project_id={two_tenants['project_id']}", headers=two_tenants["a"])
    assert own.status_code == 200, own.text
    assert two_tenants["marker"] in own.text


@pytest.mark.asyncio
async def test_unscoped_feed_hides_foreign_project_entries(http_client, two_tenants):
    resp = await http_client.get("/api/v1/activity?limit=1000", headers=two_tenants["b"])
    assert resp.status_code == 200, resp.text
    assert two_tenants["marker"] not in resp.text
    assert two_tenants["project_id"] not in resp.text

    own = await http_client.get("/api/v1/activity?limit=1000", headers=two_tenants["a"])
    assert own.status_code == 200, own.text
    assert two_tenants["marker"] in own.text
