# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Menu Studio API against a real database: publish, history, restore, import, roles, permissions.

An admin publishes the company menu; an editor reads it, keeps a personal
density and role view, and is refused when trying to publish. Restoring an old
version publishes it again as the newest one, and an import dry run changes nothing.
"""

from __future__ import annotations

import uuid

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

BASE = "/api/v1/menu-studio"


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
async def client(app_instance):
    transport = ASGITransport(app=app_instance)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def _register(client: AsyncClient, tag: str, role: str) -> dict[str, str]:
    email = f"menu-studio-{tag}-{uuid.uuid4().hex[:6]}@test.io"
    password = f"MenuStudio{tag}9x"
    reg = await client.post(
        "/api/v1/users/auth/register",
        json={"email": email, "password": password, "full_name": f"Menu {tag}", "role": "editor"},
    )
    assert reg.status_code in (200, 201), reg.text

    from sqlalchemy import update

    from app.database import async_session_factory
    from app.modules.users.models import User

    async with async_session_factory() as session:
        await session.execute(update(User).where(User.email == email.lower()).values(role=role, is_active=True))
        await session.commit()
    login = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    token = login.json().get("access_token", "")
    assert token, login.text
    return {"Authorization": f"Bearer {token}"}


def _menu(extra: list[str] | None = None) -> dict:
    routes = ["/", "/projects", "/boq", "/tendering", *(extra or [])]
    modules = {"/": "dashboards", "/projects": "projects", "/boq": "boq", "/tendering": "tendering"}
    return {
        "schema": "oe.menu/1",
        "areas": ["estimating"],
        "items": [{"route": r, "module": modules.get(r), "group": "main", "order": n} for n, r in enumerate(routes)],
        "groups": [{"id": "main", "order": 0, "labels": {}}],
        "labels": {"/boq": {"de": "LV"}},
        "density": "normal",
        "roles": {"estimator": {"add": [], "remove": ["/tendering"]}},
    }


async def test_publish_history_restore_and_role_view(client):
    admin = await _register(client, "admin", "admin")
    editor = await _register(client, "editor", "editor")

    denied = await client.post(f"{BASE}/company/versions/", headers=editor, json={"payload": _menu()})
    assert denied.status_code == 403

    first = await client.post(f"{BASE}/company/versions/", headers=admin, json={"payload": _menu(), "note": "v1"})
    assert first.status_code == 201, first.text
    v1 = first.json()["version"]
    second = await client.post(f"{BASE}/company/versions/", headers=admin, json={"payload": _menu(["/rfi"])})
    assert second.status_code == 201, second.text
    assert second.json()["diff"]["added"] == ["/rfi"]

    history = (await client.get(f"{BASE}/company/versions/", headers=editor)).json()["items"]
    assert [h["version"] for h in history][:2] == [v1["version"] + 1, v1["version"]]

    restored = await client.post(f"{BASE}/company/versions/{v1['id']}/restore/", headers=admin)
    assert restored.status_code == 201, restored.text
    assert restored.json()["version"]["restored_from"] == v1["version"]
    assert restored.json()["diff"]["removed"] == ["/rfi"]

    me = await client.put(f"{BASE}/me/", headers=editor, json={"density": "compact", "role": "estimator"})
    assert me.status_code == 200, me.text
    live = (await client.get(f"{BASE}/company/", headers=editor)).json()
    assert live["can_publish"] is False and live["personal"]["density"] == "compact"
    assert "/tendering" not in [i["route"] for i in live["effective"]["items"]]
    assert "/tendering" in [i["route"] for i in live["payload"]["items"]]

    bad_role = await client.put(f"{BASE}/me/", headers=editor, json={"role": "astronaut"})
    assert bad_role.status_code == 422


async def test_errors_block_and_import_dry_run_changes_nothing(client):
    admin = await _register(client, "imp", "admin")
    broken = _menu()
    broken["items"] = [i for i in broken["items"] if i["route"] != "/projects"]
    r = await client.post(f"{BASE}/company/versions/", headers=admin, json={"payload": broken})
    assert r.status_code == 422
    assert "menu_studio.core_present" in str(r.json())

    before = (await client.get(f"{BASE}/company/", headers=admin)).json()["version"]
    doc = _menu(["/warp"])
    doc["items"][-1]["module"] = "warp_drive"
    dry = await client.post(f"{BASE}/company/import/", headers=admin, json=doc)
    assert dry.status_code == 200, dry.text
    body = dry.json()
    assert body["dry_run"] and body["valid"] and body["diff"]["skipped"] == ["/warp"]
    assert (await client.get(f"{BASE}/company/", headers=admin)).json()["version"] == before

    shape = await client.post(f"{BASE}/company/import/", headers=admin, json={"schema": "oe.menu/1", "items": 3})
    assert shape.json()["valid"] is False and shape.json()["findings"][0]["details"]["loc"] == ["items"]

    applied = await client.post(f"{BASE}/company/import/?dry_run=false", headers=admin, json=_menu())
    assert applied.json()["version"]["version"] == (before or 0) + 1

    exported = await client.get(f"{BASE}/company/export/", headers=admin)
    assert exported.status_code == 200 and exported.json()["schema"] == "oe.menu/1"
