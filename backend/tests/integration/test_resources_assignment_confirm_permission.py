"""Confirming an assignment stays a manager's act on every route that can do it.

``POST /assignments/{id}/confirm`` needs ``resources.confirm_assignment``
(manager). The edit form PATCHes the whole assignment including its status, and
create accepts a status too, both behind ``resources.assign`` (editor). Neither
may let an editor reach a confirmed assignment the confirm endpoint would refuse.
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

_WINDOW = {"start_at": "2026-06-01T08:00:00+00:00", "end_at": "2026-06-05T17:00:00+00:00"}


@pytest_asyncio.fixture(scope="module")
async def http_client():
    from app.config import get_settings

    get_settings.cache_clear()

    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        from app.database import Base, engine
        from app.modules.resources import models as _resources_models  # noqa: F401

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client


async def _login_as(client: AsyncClient, role: str) -> dict[str, str]:
    from sqlalchemy import update

    from app.database import async_session_factory
    from app.modules.users.models import User

    email = f"{role}-{uuid.uuid4().hex[:8]}@assign-confirm.io"
    password = f"AssignConfirm{uuid.uuid4().hex[:6]}9"
    reg = await client.post(
        "/api/v1/users/auth/register",
        json={"email": email, "password": password, "full_name": f"User {role}"},
    )
    assert reg.status_code in (200, 201), reg.text
    async with async_session_factory() as s:
        await s.execute(update(User).where(User.email == email.lower()).values(role=role, is_active=True))
        await s.commit()
    login = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


async def _editor_world(client: AsyncClient) -> tuple[dict[str, str], str, str]:
    headers = await _login_as(client, "editor")
    proj = await client.post(
        "/api/v1/projects/",
        json={"name": f"Confirm gate {uuid.uuid4().hex[:6]}", "currency": "EUR"},
        headers=headers,
    )
    assert proj.status_code == 201, proj.text
    res = await client.post(
        "/api/v1/resources/resources/",
        json={
            "code": f"RES-{uuid.uuid4().hex[:6].upper()}",
            "name": "Formwork carpenter",
            "resource_type": "person",
            "default_cost_rate": "48.00",
            "currency": "EUR",
            "status": "active",
        },
        headers=headers,
    )
    assert res.status_code == 201, res.text
    return headers, proj.json()["id"], res.json()["id"]


@pytest.mark.asyncio
async def test_an_editor_cannot_confirm_through_the_edit_patch(http_client: AsyncClient) -> None:
    headers, project_id, resource_id = await _editor_world(http_client)
    created = await http_client.post(
        "/api/v1/resources/assignments/",
        json={"resource_id": resource_id, "project_id": project_id, **_WINDOW},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    assignment_id = created.json()["id"]
    assert created.json()["status"] == "proposed"

    # The dedicated endpoint refuses an editor ...
    direct = await http_client.post(f"/api/v1/resources/assignments/{assignment_id}/confirm", headers=headers)
    assert direct.status_code == 403
    # ... and so must the edit form's PATCH.
    patched = await http_client.patch(
        f"/api/v1/resources/assignments/{assignment_id}",
        json={"status": "confirmed"},
        headers=headers,
    )
    assert patched.status_code == 403, patched.text

    # The editor may still edit everything else, and may cancel.
    notes = await http_client.patch(
        f"/api/v1/resources/assignments/{assignment_id}",
        json={"status": "proposed", "notes": "crane slot moved"},
        headers=headers,
    )
    assert notes.status_code == 200, notes.text
    cancel = await http_client.patch(
        f"/api/v1/resources/assignments/{assignment_id}",
        json={"status": "cancelled"},
        headers=headers,
    )
    assert cancel.status_code == 200, cancel.text


@pytest.mark.asyncio
async def test_an_editor_cannot_create_an_assignment_already_confirmed(http_client: AsyncClient) -> None:
    headers, project_id, resource_id = await _editor_world(http_client)
    resp = await http_client.post(
        "/api/v1/resources/assignments/",
        json={"resource_id": resource_id, "project_id": project_id, "status": "confirmed", **_WINDOW},
        headers=headers,
    )
    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_an_editor_cannot_import_timecards_as_confirmed(http_client: AsyncClient) -> None:
    headers, project_id, resource_id = await _editor_world(http_client)
    row = {"resource_id": resource_id, "project_id": project_id, **_WINDOW}
    confirmed = await http_client.post(
        "/api/v1/resources/timecards/import",
        json={"rows": [row], "default_status": "confirmed"},
        headers=headers,
    )
    assert confirmed.status_code == 403, confirmed.text
    # Worked time imported as completed is the editor's own job.
    completed = await http_client.post("/api/v1/resources/timecards/import", json={"rows": [row]}, headers=headers)
    assert completed.status_code == 200, completed.text
    assert completed.json()["created_count"] == 1
