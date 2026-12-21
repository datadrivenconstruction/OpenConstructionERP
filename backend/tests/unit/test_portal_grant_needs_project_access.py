"""An internal user may only share with the client portal what they can open themselves."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.documents.models import Document
from app.modules.portal.models import PortalAccessRule, PortalUser
from app.modules.portal.router import router as portal_router
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

MANAGE = ["portal.admin.access_rules.manage"]


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session() as s:
        yield s


def _client(session: AsyncSession, user_id: uuid.UUID) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(portal_router, prefix="/v1/portal")

    async def _sess() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_session] = _sess
    app.dependency_overrides[get_current_user_id] = lambda: str(user_id)
    app.dependency_overrides[get_current_user_payload] = lambda: {
        "sub": str(user_id),
        "role": "manager",
        "permissions": MANAGE,
    }
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://t")


async def _world(session: AsyncSession) -> dict:
    owner = User(email=f"po{uuid.uuid4().hex[:8]}@test.com", hashed_password="x", role="manager")
    outsider = User(email=f"px{uuid.uuid4().hex[:8]}@test.com", hashed_password="x", role="manager")
    session.add_all([owner, outsider])
    await session.flush()
    project = Project(name="Portal share", owner_id=owner.id)
    session.add(project)
    await session.flush()
    doc = Document(project_id=project.id, name="Warranty.pdf")
    client = PortalUser(email=f"c{uuid.uuid4().hex[:8]}@client.io", portal_role="client", status="active")
    session.add_all([doc, client])
    await session.flush()
    return {"owner": owner, "outsider": outsider, "project": project, "doc": doc, "client": client}


async def _rules(session: AsyncSession, portal_user_id: uuid.UUID) -> list[PortalAccessRule]:
    stmt = select(PortalAccessRule).where(PortalAccessRule.portal_user_id == portal_user_id)
    return list((await session.execute(stmt)).scalars())


@pytest.mark.asyncio
async def test_outsider_cannot_share_a_project_or_its_document(session: AsyncSession) -> None:
    w = await _world(session)
    async with _client(session, w["outsider"].id) as c:
        for kind, rid in (("project", w["project"].id), ("document", w["doc"].id)):
            body = {"portal_user_id": str(w["client"].id), "resource_type": kind, "resource_id": str(rid)}
            resp = await c.post("/v1/portal/admin/access-rules", json=body)
            assert resp.status_code == 404, resp.text
    assert await _rules(session, w["client"].id) == []


@pytest.mark.asyncio
async def test_owner_shares_and_outsider_cannot_revoke(session: AsyncSession) -> None:
    w = await _world(session)
    body = {"portal_user_id": str(w["client"].id), "resource_type": "document", "resource_id": str(w["doc"].id)}
    async with _client(session, w["owner"].id) as c:
        resp = await c.post("/v1/portal/admin/access-rules", json=body)
        assert resp.status_code == 201, resp.text
        rule_id = resp.json()["id"]
    async with _client(session, w["outsider"].id) as c:
        assert (await c.delete(f"/v1/portal/admin/access-rules/{rule_id}")).status_code == 404
    assert len(await _rules(session, w["client"].id)) == 1


@pytest.mark.asyncio
async def test_rule_list_hides_rules_of_projects_outside_reach(session: AsyncSession) -> None:
    w = await _world(session)
    session.add_all(
        [
            PortalAccessRule(
                portal_user_id=w["client"].id, resource_type="project", resource_id=w["project"].id, permission="view"
            ),
            PortalAccessRule(
                portal_user_id=w["client"].id, resource_type="document", resource_id=w["doc"].id, permission="view"
            ),
        ]
    )
    await session.flush()
    query = {"portal_user_id": str(w["client"].id)}
    async with _client(session, w["outsider"].id) as c:
        listed = await c.get("/v1/portal/admin/access-rules", params=query)
    assert listed.status_code == 200, listed.text
    assert listed.json()["items"] == [] and listed.json()["total"] == 0
    async with _client(session, w["owner"].id) as c:
        listed = await c.get("/v1/portal/admin/access-rules", params=query)
    assert {r["resource_type"] for r in listed.json()["items"]} == {"project", "document"}
    assert listed.json()["total"] == 2
