"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Pre-release security regression — Pipeline Builder auth gating.

The Pipeline Builder router is auto-mounted by the module loader, which
injects NO global auth dependency (auth in this codebase is per-route).
Phase 1 shipped several endpoints — including ``DELETE /{id}`` — taking
only a DB session, so they were reachable unauthenticated (data exposure
+ unauthenticated destructive delete / IDOR). Every read/mutate endpoint
now carries a ``CurrentUserId`` gate. These tests pin that: an anonymous
request must never reach pipeline data.

Test isolation (``feedback_test_isolation.md``): the per-session
PostgreSQL database is provided by ``backend/tests/conftest.py``; the
production database is never touched.

Run:
    cd backend
    python -m pytest tests/integration/test_pipelines_auth.py -v --tb=short
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import create_app


@pytest_asyncio.fixture(scope="module")
async def client() -> AsyncClient:
    app = create_app()

    @asynccontextmanager
    async def lifespan_ctx():
        async with app.router.lifespan_context(app):
            yield

    async with lifespan_ctx():
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac


@pytest_asyncio.fixture
async def auth_headers(client: AsyncClient) -> dict[str, str]:
    unique = uuid.uuid4().hex[:8]
    email = f"pipelines-{unique}@smoke.io"
    password = f"PipelinesTest{unique}9!"
    reg = await client.post(
        "/api/v1/users/auth/register",
        json={"email": email, "password": password, "full_name": "Pipelines Tester"},
    )
    assert reg.status_code == 201, reg.text
    resp = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    token = resp.json().get("access_token", "")
    assert token, resp.text
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_an_authenticated_caller_reaches_the_pipeline_reads(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    """The positive half: the two tests below pass on a router that refuses everyone.

    Both of them assert only that an anonymous request is turned away, and a
    dead route, an unmounted module or a blanket deny satisfies that as readily
    as a working gate does. So one caller has to get through, or "the gate
    works" is indistinguishable from "the feature is gone". These two paths take
    no id and no project, so a fresh user with no data still reaches 200.
    """
    for path in ("/api/v1/pipelines/", "/api/v1/pipelines/node-types/"):
        resp = await client.get(path, headers=auth_headers)
        assert resp.status_code == 200, f"GET {path} must serve an authenticated caller, got {resp.status_code}"


@pytest.mark.asyncio
async def test_pipeline_reads_require_auth(client: AsyncClient) -> None:
    pid = str(uuid.uuid4())
    for method, path in [
        ("GET", "/api/v1/pipelines/"),
        ("GET", "/api/v1/pipelines/node-types/"),
        ("GET", f"/api/v1/pipelines/{pid}"),
        ("GET", f"/api/v1/pipelines/{pid}/runs/"),
        ("GET", f"/api/v1/pipelines/runs/{pid}"),
    ]:
        resp = await client.request(method, path)
        assert resp.status_code in (401, 403), f"{method} {path} must require auth, got {resp.status_code}"


@pytest.mark.asyncio
async def test_pipeline_mutations_require_auth(client: AsyncClient) -> None:
    pid = str(uuid.uuid4())
    # The unauthenticated DELETE was the most dangerous gap — assert it 401s
    # BEFORE any row is loaded or deleted.
    for method, path, body in [
        ("POST", "/api/v1/pipelines/", {"name": "x", "graph": {"nodes": [], "edges": []}}),
        ("PUT", f"/api/v1/pipelines/{pid}", {"name": "y"}),
        ("DELETE", f"/api/v1/pipelines/{pid}", None),
        ("POST", f"/api/v1/pipelines/{pid}/run", {}),
    ]:
        resp = await client.request(method, path, json=body)
        assert resp.status_code in (401, 403), f"{method} {path} must require auth, got {resp.status_code}"


async def _fresh_viewer_headers(client: AsyncClient) -> dict[str, str]:
    """Register two accounts (the first on an empty DB may be promoted); return the second's headers."""
    headers: dict[str, str] = {}
    for _ in range(2):
        unique = uuid.uuid4().hex[:8]
        email = f"pl-rbac-{unique}@smoke.io"
        password = f"PipelinesTest{unique}9!"
        reg = await client.post(
            "/api/v1/users/auth/register",
            json={"email": email, "password": password, "full_name": "Pipelines User"},
        )
        assert reg.status_code == 201, reg.text
        login = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    return headers


@pytest.mark.asyncio
async def test_default_role_can_create_run_and_delete_own_pipeline(client: AsyncClient) -> None:
    """Default (viewer) users keep creating/running their own pipelines."""
    headers = await _fresh_viewer_headers(client)
    body = {"name": "mine", "graph": {"nodes": [], "edges": []}}
    created = await client.post("/api/v1/pipelines/", json=body, headers=headers)
    assert created.status_code == 201, created.text
    pid = created.json()["id"]
    assert (await client.put(f"/api/v1/pipelines/{pid}", json={"name": "renamed"}, headers=headers)).status_code == 200
    run = await client.post(f"/api/v1/pipelines/{pid}/run", json={}, headers=headers)
    assert run.status_code != 403, run.text
    assert (await client.delete(f"/api/v1/pipelines/{pid}", headers=headers)).status_code == 204


@pytest.mark.asyncio
async def test_role_lacking_the_permission_gets_403(client: AsyncClient) -> None:
    """An admin can tighten pipelines.write / .run; reads stay open."""
    from app.core.permissions import Role, permission_registry

    prev_w = permission_registry.set_min_role("pipelines.write", Role.EDITOR)
    prev_r = permission_registry.set_min_role("pipelines.run", Role.EDITOR)
    try:
        headers = await _fresh_viewer_headers(client)
        pid = str(uuid.uuid4())
        body = {"name": "x", "graph": {"nodes": [], "edges": []}}
        assert (await client.get("/api/v1/pipelines/", headers=headers)).status_code == 200
        assert (await client.post("/api/v1/pipelines/", json=body, headers=headers)).status_code == 403
        assert (await client.put(f"/api/v1/pipelines/{pid}", json={"name": "y"}, headers=headers)).status_code == 403
        assert (await client.delete(f"/api/v1/pipelines/{pid}", headers=headers)).status_code == 403
        assert (await client.post(f"/api/v1/pipelines/{pid}/run", json={}, headers=headers)).status_code == 403
    finally:
        permission_registry.set_min_role("pipelines.write", prev_w)
        permission_registry.set_min_role("pipelines.run", prev_r)


def test_pipeline_permissions_are_registered() -> None:
    from app.core.permissions import Role, permission_registry
    from app.modules.pipelines.permissions import register_pipelines_permissions

    register_pipelines_permissions()
    assert permission_registry.role_has_permission(Role.VIEWER, "pipelines.read")
    # Default role keeps today's behaviour; admins can raise these via set_min_role.
    assert permission_registry.role_has_permission(Role.VIEWER, "pipelines.write")
    assert permission_registry.role_has_permission(Role.VIEWER, "pipelines.run")
