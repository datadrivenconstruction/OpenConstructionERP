"""4D task types on activities: default, validation, update, interchange round-trip."""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

TYPES = ["construct", "demolish", "temporary", "install", "maintain"]


@pytest_asyncio.fixture(scope="module")
async def app_instance():
    from app.config import get_settings

    get_settings.cache_clear()

    from app.main import create_app

    app = create_app()

    async with app.router.lifespan_context(app):
        from app.database import Base, engine
        from app.modules.schedule import models as _schedule_models  # noqa: F401

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        yield app


@pytest_asyncio.fixture(scope="module")
async def http_client(app_instance):
    transport = ASGITransport(app=app_instance)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest_asyncio.fixture(scope="module")
async def ctx(http_client):
    from sqlalchemy import update

    from app.database import async_session_factory
    from app.modules.users.models import User

    email = f"task-types-{uuid.uuid4().hex[:8]}@schedule.io"
    password = f"TaskType{uuid.uuid4().hex[:6]}9"
    reg = await http_client.post(
        "/api/v1/users/auth/register",
        json={"email": email, "password": password, "full_name": "Task Types"},
    )
    assert reg.status_code in (200, 201), reg.text
    async with async_session_factory() as s:
        await s.execute(update(User).where(User.email == email.lower()).values(role="admin", is_active=True))
        await s.commit()
    login = await http_client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    proj = await http_client.post(
        "/api/v1/projects/",
        json={"name": f"Types {uuid.uuid4().hex[:6]}", "description": "t", "currency": "EUR"},
        headers=headers,
    )
    assert proj.status_code == 201, proj.text
    sched = await http_client.post(
        "/api/v1/schedule/schedules/",
        json={
            "project_id": proj.json()["id"],
            "name": "Types",
            "start_date": "2026-05-01",
            "end_date": "2026-09-30",
        },
        headers=headers,
    )
    assert sched.status_code == 201, sched.text
    return proj.json()["id"], sched.json()["id"], headers


async def _create(client, ctx, **extra):
    _, sid, headers = ctx
    body = {
        "name": "A",
        "wbs_code": uuid.uuid4().hex[:8],
        "start_date": "2026-05-04",
        "end_date": "2026-05-15",
        **extra,
    }
    return await client.post(f"/api/v1/schedule/schedules/{sid}/activities/", json=body, headers=headers)


@pytest.mark.asyncio
async def test_task_type_defaults_to_construct(http_client, ctx):
    resp = await _create(http_client, ctx)
    assert resp.status_code == 201, resp.text
    assert resp.json()["task_type"] == "construct"


@pytest.mark.asyncio
@pytest.mark.parametrize("task_type", TYPES)
async def test_each_type_is_stored_and_read_back(http_client, ctx, task_type):
    created = await _create(http_client, ctx, task_type=task_type)
    assert created.status_code == 201, created.text
    assert created.json()["task_type"] == task_type
    _, sid, headers = ctx
    listed = await http_client.get(f"/api/v1/schedule/schedules/{sid}/activities/", headers=headers)
    rows = listed.json() if isinstance(listed.json(), list) else listed.json()["items"]
    assert {r["id"]: r["task_type"] for r in rows}[created.json()["id"]] == task_type


@pytest.mark.asyncio
async def test_unknown_type_is_rejected(http_client, ctx):
    resp = await _create(http_client, ctx, task_type="explode")
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_update_changes_the_type_and_an_unrelated_patch_keeps_it(http_client, ctx):
    _, _, headers = ctx
    aid = (await _create(http_client, ctx)).json()["id"]
    resp = await http_client.patch(
        f"/api/v1/schedule/activities/{aid}", json={"task_type": "demolish"}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["task_type"] == "demolish"
    resp = await http_client.patch(f"/api/v1/schedule/activities/{aid}", json={"name": "Renamed"}, headers=headers)
    assert resp.json()["task_type"] == "demolish"
    bad = await http_client.patch(f"/api/v1/schedule/activities/{aid}", json={"task_type": None}, headers=headers)
    assert bad.status_code == 422


@pytest.mark.asyncio
async def test_export_import_round_trip_keeps_every_type(http_client, ctx):
    project_id, sid, headers = ctx
    for t in TYPES:
        assert (await _create(http_client, ctx, name=f"rt-{t}", wbs_code=f"rt.{t}", task_type=t)).status_code == 201
    exported = await http_client.get(f"/api/v1/schedule/schedules/{sid}/export", headers=headers)
    assert exported.status_code == 200, exported.text
    doc = exported.json()["document"]
    sent = {a["name"]: a["task_type"] for a in doc["activities"] if a["name"].startswith("rt-")}
    assert sent == {f"rt-{t}": t for t in TYPES}

    imported = await http_client.post(
        "/api/v1/schedule/schedules/import", json={"project_id": project_id, "document": doc}, headers=headers
    )
    assert imported.status_code == 201, imported.text
    new_sid = imported.json()["schedule_id"]
    listed = await http_client.get(f"/api/v1/schedule/schedules/{new_sid}/activities/", headers=headers)
    rows = listed.json() if isinstance(listed.json(), list) else listed.json()["items"]
    got = {r["name"]: r["task_type"] for r in rows if r["name"].startswith("rt-")}
    assert got == {f"rt-{t}": t for t in TYPES}


@pytest.mark.asyncio
async def test_import_of_an_older_or_odd_document_falls_back_to_construct(http_client, ctx):
    project_id, sid, headers = ctx
    doc = (await http_client.get(f"/api/v1/schedule/schedules/{sid}/export", headers=headers)).json()["document"]
    for a in doc["activities"]:
        if a["name"] == "rt-demolish":
            a["task_type"] = "bogus"
        if a["name"] == "rt-install":
            del a["task_type"]
    imported = await http_client.post(
        "/api/v1/schedule/schedules/import", json={"project_id": project_id, "document": doc}, headers=headers
    )
    assert imported.status_code == 201, imported.text
    listed = await http_client.get(
        f"/api/v1/schedule/schedules/{imported.json()['schedule_id']}/activities/", headers=headers
    )
    rows = listed.json() if isinstance(listed.json(), list) else listed.json()["items"]
    got = {r["name"]: r["task_type"] for r in rows}
    assert got["rt-demolish"] == "construct"
    assert got["rt-install"] == "construct"
    assert got["rt-temporary"] == "temporary"


@pytest.mark.asyncio
async def test_gantt_payload_carries_the_type(http_client, ctx):
    _, sid, headers = ctx
    made = await _create(http_client, ctx, name="gantt-tmp", task_type="temporary")
    assert made.status_code == 201, made.text
    gantt = await http_client.get(f"/api/v1/schedule/schedules/{sid}/gantt/", headers=headers)
    assert gantt.status_code == 200, gantt.text
    got = {a["id"]: a.get("task_type") for a in gantt.json()["activities"]}
    assert got[made.json()["id"]] == "temporary"
