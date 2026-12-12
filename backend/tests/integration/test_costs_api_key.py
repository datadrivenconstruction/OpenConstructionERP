# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""Read routes of the cost base accept an X-API-Key, narrowed by the key's own scopes."""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

COSTS = "/api/v1/costs"


@pytest_asyncio.fixture(scope="module")
async def app_instance():
    from app.config import get_settings

    get_settings.cache_clear()

    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        yield app


@pytest_asyncio.fixture(scope="module")
async def http_client(app_instance):
    transport = ASGITransport(app=app_instance)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest_asyncio.fixture(scope="module")
async def bearer(http_client):
    email = f"costkey-{uuid.uuid4().hex[:8]}@cost-key.io"
    password = f"CostKey{uuid.uuid4().hex[:6]}9!"
    registered = await http_client.post(
        "/api/v1/users/auth/register", json={"email": email, "password": password, "full_name": "Cost Key"}
    )
    assert registered.status_code in (200, 201), registered.text
    from sqlalchemy import update

    from app.database import async_session_factory
    from app.modules.users.models import User

    async with async_session_factory() as session:
        await session.execute(update(User).where(User.email == email.lower()).values(role="editor", is_active=True))
        await session.commit()
    logged_in = await http_client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    assert logged_in.status_code == 200, logged_in.text
    return {"Authorization": f"Bearer {logged_in.json()['access_token']}"}


async def _key(client: AsyncClient, bearer: dict, permissions: list[str] | None = None) -> str:
    body: dict = {"name": f"cost-{uuid.uuid4().hex[:6]}", "description": "cost data"}
    if permissions is not None:
        body["permissions"] = permissions
    created = await client.post("/api/v1/users/me/api-keys/", json=body, headers=bearer)
    assert created.status_code in (200, 201), created.text
    return created.json()["key"]


@pytest.mark.asyncio
async def test_search_and_autocomplete_accept_an_api_key(http_client, bearer):
    key = await _key(http_client, bearer)
    found = await http_client.get(f"{COSTS}/", params={"q": "concrete", "limit": 5}, headers={"X-API-Key": key})
    assert found.status_code == 200, found.text
    assert found.headers.get("x-ratelimit-limit")
    auto = await http_client.get(f"{COSTS}/autocomplete/", params={"q": "concrete"}, headers={"X-API-Key": key})
    assert auto.status_code == 200, auto.text


@pytest.mark.asyncio
async def test_no_credentials_and_a_wrong_key_are_refused(http_client):
    assert (await http_client.get(f"{COSTS}/", params={"q": "concrete"})).status_code == 401
    wrong = await http_client.get(f"{COSTS}/", params={"q": "concrete"}, headers={"X-API-Key": "oe_not_a_key"})
    assert wrong.status_code == 401


@pytest.mark.asyncio
async def test_a_key_scoped_to_other_permissions_cannot_read_costs(http_client, bearer):
    key = await _key(http_client, bearer, permissions=["projects.read"])
    res = await http_client.get(f"{COSTS}/", params={"q": "concrete"}, headers={"X-API-Key": key})
    assert res.status_code == 403, res.text
