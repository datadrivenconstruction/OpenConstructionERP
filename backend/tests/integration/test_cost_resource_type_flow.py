"""A cost item's resource type is stored, filterable, imported and carried into a bill position."""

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

    email = f"rt-{uuid.uuid4().hex[:8]}@restype.io"
    password = f"ResType{uuid.uuid4().hex[:6]}9"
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


async def _create(client, headers, code, rtype, region):
    resp = await client.post(
        "/api/v1/costs/",
        json={
            "code": code,
            "description": f"Item {code}",
            "unit": "h",
            "rate": "45.50",
            "currency": "USD",
            "region": region,
            "classification": {"resource_type": rtype},
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.mark.asyncio
async def test_type_is_stored_filtered_and_carried_into_the_bill(http_client, headers):
    region = f"RT_{uuid.uuid4().hex[:6]}"
    labor = await _create(http_client, headers, f"L-{region}", "Labour", region)
    await _create(http_client, headers, f"M-{region}", "material", region)
    assert labor["resource_type"] == "labor"

    found = await http_client.get(f"/api/v1/costs/?region={region}&resource_type=labor", headers=headers)
    assert found.status_code == 200, found.text
    assert [i["code"] for i in found.json()["items"]] == [f"L-{region}"]

    edited = await http_client.patch(
        f"/api/v1/costs/{labor['id']}",
        json={"classification": {"resource_type": "equipment"}},
        headers=headers,
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["resource_type"] == "equipment"

    bad = await http_client.patch(
        f"/api/v1/costs/{labor['id']}", json={"classification": {"resource_type": "gizmo"}}, headers=headers
    )
    assert bad.status_code == 422

    project = await http_client.post(
        "/api/v1/projects/", json={"name": f"RT {region}", "region": "DACH", "currency": "USD"}, headers=headers
    )
    boq = await http_client.post(
        "/api/v1/boq/boqs/", json={"project_id": project.json()["id"], "name": "Bid"}, headers=headers
    )
    boq_id = boq.json()["id"]
    pos = await http_client.post(
        f"/api/v1/boq/boqs/{boq_id}/positions/",
        json={
            "boq_id": boq_id,
            "ordinal": "0001",
            "description": "Crane hire",
            "unit": "h",
            "quantity": 2.0,
            "unit_rate": 45.5,
            "metadata": {"cost_item_code": f"L-{region}"},
        },
        headers=headers,
    )
    assert pos.status_code == 201, pos.text

    enrich = await http_client.post(f"/api/v1/boq/boqs/{boq_id}/enrich-resources/", json={}, headers=headers)
    assert enrich.status_code == 200, enrich.text
    bill = (await http_client.get(f"/api/v1/boq/boqs/{boq_id}", headers=headers)).json()
    resources = bill["positions"][0]["metadata"]["resources"]
    assert [r["type"] for r in resources] == ["equipment"]
    assert resources[0]["unit_rate"] == 45.5


@pytest.mark.asyncio
async def test_import_maps_type_column_and_warns_on_unknown(http_client, headers):
    tag = uuid.uuid4().hex[:6]
    csv_text = (
        "Code;Description;Unit;Price;Type\r\n"
        f"A-{tag};Rebar \u2014 grade 60;t;900;Material\r\n"
        f"B-{tag};Crew;h;45;L\r\n"
        f"C-{tag};Lift;h;60;Plant\r\n"
        f"D-{tag};Odd;ea;5;gizmo\r\n"
    )
    resp = await http_client.post(
        "/api/v1/costs/import/file/",
        files={"file": ("mine.csv", csv_text.encode("cp1252"), "text/csv")},
        data={"catalog_name": f"Mine {tag}", "catalog_currency": "USD"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["imported"] == 4
    assert [w["code"] for w in body["warnings"]] == ["unknown_resource_type"]

    listed = await http_client.get(f"/api/v1/costs/?catalog_id={body['catalog_id']}&limit=10", headers=headers)
    by_code = {i["code"]: i for i in listed.json()["items"]}
    assert by_code[f"A-{tag}"]["description"] == "Rebar \u2014 grade 60"
    assert {k.split("-")[0]: v["resource_type"] for k, v in by_code.items()} == {
        "A": "material",
        "B": "labor",
        "C": "equipment",
        "D": "material",
    }


async def _add_position(client, headers, boq_id, ordinal, resources=None):
    body = {
        "boq_id": boq_id,
        "ordinal": ordinal,
        "description": f"Position {ordinal}",
        "unit": "h",
        "quantity": 10.0,
        "unit_rate": 50.0,
    }
    if resources:
        body["metadata"] = {"resources": resources}
    resp = await client.post(f"/api/v1/boq/boqs/{boq_id}/positions/", json=body, headers=headers)
    assert resp.status_code == 201, resp.text


@pytest.mark.asyncio
async def test_sync_adds_only_new_positions_and_reports_the_gap(http_client, headers):
    project = await http_client.post(
        "/api/v1/projects/",
        json={"name": f"Sync {uuid.uuid4().hex[:6]}", "region": "DACH", "currency": "USD"},
        headers=headers,
    )
    project_id = project.json()["id"]
    boq = await http_client.post("/api/v1/boq/boqs/", json={"project_id": project_id, "name": "Bid"}, headers=headers)
    boq_id = boq.json()["id"]
    labor = [{"name": "Crew", "type": "labor", "unit": "h", "quantity": 1, "unit_rate": 50, "total": 50}]
    await _add_position(http_client, headers, boq_id, "0001", labor)
    await _add_position(http_client, headers, boq_id, "0002")

    base = f"/api/v1/costmodel/projects/{project_id}/5d"
    status_url = f"{base}/budget-sync-status/?boq_id={boq_id}"
    before = (await http_client.get(status_url, headers=headers)).json()
    assert (before["positions"], before["wired"], before["unwired"]) == (2, 0, 2)

    first = await http_client.post(f"{base}/generate-budget/", json={"boq_id": boq_id}, headers=headers)
    assert first.status_code == 201, first.text
    first_lines = first.json()
    assert sorted(line["category"] for line in first_lines) == ["labor", "other"]

    synced = (await http_client.get(status_url, headers=headers)).json()
    assert synced["unwired"] == 0

    await _add_position(http_client, headers, boq_id, "0003", labor)
    gap = (await http_client.get(status_url, headers=headers)).json()
    assert gap["unwired"] == 1

    second = await http_client.post(f"{base}/generate-budget/", json={"boq_id": boq_id}, headers=headers)
    assert second.status_code == 201, second.text
    added = second.json()
    assert len(added) == 1 and added[0]["category"] == "labor"
    assert {line["id"] for line in added}.isdisjoint({line["id"] for line in first_lines})
