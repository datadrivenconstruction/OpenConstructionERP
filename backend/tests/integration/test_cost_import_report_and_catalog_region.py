"""Cost import reports rows without a unit and refuses accounting negatives; a catalogue item stays in its catalogue region."""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import app.modules.boq.models  # noqa: F401
import app.modules.costs.models  # noqa: F401
import app.modules.projects.models  # noqa: F401
import app.modules.users.models  # noqa: F401


@pytest_asyncio.fixture(scope="module")
async def http_client():
    from app.config import get_settings

    get_settings.cache_clear()

    from app.main import create_app

    fastapi_app = create_app()
    async with fastapi_app.router.lifespan_context(fastapi_app):
        from app.database import Base, engine

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as ac:
            yield ac


@pytest_asyncio.fixture(scope="module")
async def headers(http_client):
    from sqlalchemy import update

    from app.database import async_session_factory
    from app.modules.users.models import User

    email = f"ci-{uuid.uuid4().hex[:8]}@costimport.io"
    password = f"CostImp{uuid.uuid4().hex[:6]}9"
    reg = await http_client.post(
        "/api/v1/users/auth/register",
        json={"email": email, "password": password, "full_name": "Resource Type"},
    )
    assert reg.status_code in (200, 201), reg.text
    async with async_session_factory() as s:
        await s.execute(update(User).where(User.email == email.lower()).values(role="admin", is_active=True))
        await s.commit()
    login = await http_client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _csv(*lines: str) -> dict:
    return {"file": ("prices.csv", "\n".join(lines).encode("utf-8"), "text/csv")}


@pytest.mark.asyncio
async def test_rows_without_a_unit_column_are_reported_and_negatives_refused(http_client, headers):
    name = f"CI {uuid.uuid4().hex[:6]}"
    resp = await http_client.post(
        "/api/v1/costs/import/file/",
        files=_csv("code,description,rate", "A1,Concrete,100.00", "A2,Credit,(1 234.50)"),
        data={"catalog_name": name, "catalog_currency": "EUR"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["imported"] == 1
    assert body["missing_unit_count"] == 2
    assert any(w["code"] == "missing_unit" for w in body["warnings"])
    assert len(body["errors"]) == 1
    assert "negative" in body["errors"][0]["error"]


@pytest.mark.asyncio
async def test_catalogue_item_cannot_move_into_another_region(http_client, headers):
    name = f"CI {uuid.uuid4().hex[:6]}"
    resp = await http_client.post(
        "/api/v1/costs/import/file/",
        files=_csv("code,description,unit,rate", "B1,Screed,m2,10"),
        data={"catalog_name": name, "catalog_currency": "EUR"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    listed = await http_client.get("/api/v1/costs/", params={"region": name, "limit": 5}, headers=headers)
    assert listed.status_code == 200, listed.text
    payload = listed.json()
    item = (payload["items"] if isinstance(payload, dict) else payload)[0]
    moved = await http_client.patch(f"/api/v1/costs/{item['id']}", json={"region": "DE_BERLIN"}, headers=headers)
    assert moved.status_code == 422, moved.text
    assert moved.json()["detail"]["code"] == "region_outside_catalog"
    same = await http_client.patch(f"/api/v1/costs/{item['id']}", json={"region": name}, headers=headers)
    assert same.status_code == 200, same.text
