"""GET /legal-entities/entities/ answers 200 for every flag value, never 422 on the settings screen."""

from __future__ import annotations

import asyncio
import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import create_app

pytestmark = __import__("pytest").mark.asyncio


@pytest_asyncio.fixture(scope="module")
async def client():
    app = create_app()
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield ac


async def _login(client, admin):
    unique = uuid.uuid4().hex[:8]
    email, password = f"le-{unique}@test.io", f"Legal{unique}9"
    reg = await client.post(
        "/api/v1/users/auth/register", json={"email": email, "password": password, "full_name": "Le"}
    )
    assert reg.status_code == 201, reg.text
    if admin:
        from ._auth_helpers import promote_to_admin

        await promote_to_admin(email)
    for attempt in range(3):
        data = (await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})).json()
        if data.get("access_token"):
            return {"Authorization": f"Bearer {data['access_token']}"}
        await asyncio.sleep(5 * (attempt + 1))
    raise AssertionError(data)


@pytest.mark.parametrize(
    "query",
    ["", "?include_inactive=true", "?include_inactive=false", "?include_inactive=", "?include_inactive=undefined"],
)
async def test_list_answers_200_for_every_flag_the_app_can_send(client: AsyncClient, query: str) -> None:
    headers = await _login(client, True)
    res = await client.get("/api/v1/legal-entities/entities/" + query, headers=headers)
    assert res.status_code == 200, res.text
    assert "items" in res.json()
