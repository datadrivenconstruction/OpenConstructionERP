# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""GET /api/v1/global-search returns project-bound rows only from projects the caller can open."""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker

import app.config as app_config
import app.dependencies as deps
from app.core.global_search_router import router as search_router
from app.modules.boq.models import BOQ, Position
from app.modules.documents.models import Document
from app.modules.projects.models import Project
from app.modules.rfi.models import RFI
from app.modules.tasks.models import Task
from app.modules.users.models import User
from app.modules.users.service import create_access_token
from tests._pg import isolated_engine

ORIGINAL_GET_SETTINGS = app_config.get_settings


@pytest_asyncio.fixture
async def env(monkeypatch: pytest.MonkeyPatch):
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setattr(deps, "async_session_factory", factory)
        settings = ORIGINAL_GET_SETTINGS()
        app = FastAPI()
        app.include_router(search_router)
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        try:
            yield {"client": client, "factory": factory, "settings": settings}
        finally:
            await client.aclose()


async def _user(env: dict, role: str) -> User:
    async with env["factory"]() as s:
        u = User(email=f"gs-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", full_name="GS", role=role)
        s.add(u)
        await s.commit()
        return u


async def _project_with_rows(env: dict, owner: User, token: str) -> uuid.UUID:
    async with env["factory"]() as s:
        p = Project(name=f"P {token}", owner_id=owner.id, currency="EUR", region="DE_BERLIN")
        s.add(p)
        await s.flush()
        boq = BOQ(project_id=p.id, name="b")
        s.add(boq)
        await s.flush()
        s.add_all(
            [
                Document(project_id=p.id, name=f"doc {token}", description=""),
                Position(boq_id=boq.id, ordinal="1", description=f"pos {token}", unit="m3"),
                Task(project_id=p.id, task_type="task", title=f"task {token}"),
                RFI(project_id=p.id, rfi_number="RFI-1", subject=f"rfi {token}", question=token, raised_by=owner.id),
            ]
        )
        await s.commit()
        return p.id


async def _search(env: dict, user: User, q: str, **params: str) -> list[dict]:
    token = create_access_token(user, env["settings"])
    r = await env["client"].get(
        "/api/v1/global-search", params={"q": q, **params}, headers={"Authorization": f"Bearer {token}"}
    )
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.asyncio
async def test_user_a_does_not_see_rows_of_user_bs_project(env) -> None:
    token = uuid.uuid4().hex[:10]
    a = await _user(env, "editor")
    b = await _user(env, "editor")
    project_b = await _project_with_rows(env, b, token)

    assert await _search(env, a, token) == []
    # Naming B's project is answered as not found, so its existence does not leak either.
    r = await env["client"].get(
        "/api/v1/global-search",
        params={"q": token, "project_id": str(project_b)},
        headers={"Authorization": f"Bearer {create_access_token(a, env['settings'])}"},
    )
    assert r.status_code == 404, r.text
    assert token not in r.text


@pytest.mark.asyncio
async def test_owner_and_admin_still_find_the_rows(env) -> None:
    token = uuid.uuid4().hex[:10]
    owner = await _user(env, "editor")
    admin = await _user(env, "admin")
    await _project_with_rows(env, owner, token)

    for who in (owner, admin):
        modules = {r["module"] for r in await _search(env, who, token)}
        assert {"documents", "boq", "tasks", "rfi"} <= modules, modules
