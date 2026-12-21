"""Sidebar badge counts must not be readable for a project the caller is not a member of."""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

pytestmark = pytest.mark.tenant_isolation


@pytest_asyncio.fixture(scope="module")
async def http_client():
    from app.config import get_settings

    get_settings.cache_clear()
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        from app.database import Base, engine

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield ac


async def _user(client: AsyncClient, tag: str, role: str) -> dict[str, str]:
    from sqlalchemy import update

    from app.database import async_session_factory
    from app.modules.users.models import User

    email = f"{tag}-{uuid.uuid4().hex[:8]}@sidebar-idor.io"
    password = f"SideIdor{uuid.uuid4().hex[:6]}9"
    reg = await client.post(
        "/api/v1/users/auth/register", json={"email": email, "password": password, "full_name": f"User {tag}"}
    )
    assert reg.status_code in (200, 201), reg.text
    async with async_session_factory() as s:
        await s.execute(update(User).where(User.email == email.lower()).values(is_active=True, role=role))
        await s.commit()
    login = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


@pytest.mark.asyncio
async def test_outsider_gets_404_owner_gets_counts(http_client):
    owner = await _user(http_client, "a", "admin")
    outsider = await _user(http_client, "b", "editor")
    proj = await http_client.post(
        "/api/v1/projects/", json={"name": f"Badges-A {uuid.uuid4().hex[:6]}", "currency": "EUR"}, headers=owner
    )
    assert proj.status_code == 201, proj.text
    url = f"/api/v1/sidebar/badges/?project_id={proj.json()['id']}"

    resp = await http_client.get(url, headers=outsider)
    assert resp.status_code == 404, resp.text

    ok = await http_client.get(url, headers=owner)
    assert ok.status_code == 200, ok.text
    assert set(ok.json()) == {"tasks_open", "rfi_open", "safety_open"}
