# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Agent rules HTTP surface: permission gates, owner-only access, envelopes, dry run without writes."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.agent_rules.router import router
from app.modules.erp_chat.models import ChatAction
from tests.modules.agent_rules.conftest import make_project, make_rfi, make_user

pytestmark = pytest.mark.asyncio
PREFIX = "/api/v1/agent-rules"


def _client(session, user_id: uuid.UUID, role: str) -> AsyncClient:
    app = FastAPI()
    app.include_router(router, prefix=PREFIX)

    async def _session() -> AsyncIterator[Any]:
        yield session

    async def _uid() -> str:
        return str(user_id)

    async def _payload() -> dict[str, Any]:
        return {"sub": str(user_id), "role": role, "permissions": []}

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user_id] = _uid
    app.dependency_overrides[get_current_user_payload] = _payload
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_viewer_reads_catalog_but_cannot_create(session) -> None:
    viewer = await make_user(session, role="viewer")
    project = await make_project(session, viewer.id)
    async with _client(session, viewer.id, "viewer") as c:
        cat = await c.get(f"{PREFIX}/catalog")
        assert cat.status_code == 200
        assert {t["key"] for t in cat.json()["templates"]} == {
            "unpriced_boq_lines",
            "rfi_overdue",
            "budget_overrun",
            "missing_submittal",
            "change_order_impact",
        }
        r = await c.post(f"{PREFIX}/", json={"project_id": str(project.id), "name": "x", "template_key": "rfi_overdue"})
        assert r.status_code == 403


async def test_owner_flow_and_stranger_sees_nothing(session) -> None:
    owner = await make_user(session)
    stranger = await make_user(session)
    project = await make_project(session, owner.id)
    await make_rfi(session, project.id, owner.id, number="RFI-1", due="2020-01-01")
    async with _client(session, owner.id, "editor") as c:
        created = await c.post(
            f"{PREFIX}/", json={"project_id": str(project.id), "name": "Overdue", "template_key": "rfi_overdue"}
        )
        assert created.status_code == 201, created.text
        rid = created.json()["id"]
        listed = (await c.get(f"{PREFIX}/", params={"project_id": str(project.id)})).json()
        assert listed["total"] == 1 and listed["items"][0]["id"] == rid
        dry = await c.post(f"{PREFIX}/{rid}/run", json={"dry_run": True, "window_days": 30})
        assert dry.status_code == 200 and dry.json()["matched"] == 1
        assert dry.json()["results"][0]["proposals"][0]["outcome"] == "would_propose"
        assert (await session.execute(select(ChatAction).where(ChatAction.source == "rule"))).first() is None
        runs = (await c.get(f"{PREFIX}/{rid}/runs")).json()
        assert runs["total"] == 1 and runs["items"][0]["results"] == []
        bad = await c.patch(
            f"{PREFIX}/{rid}", json={"definition": {"source": "rfis", "actions": [{"tool": "drop_table"}]}}
        )
        assert bad.status_code == 422 and bad.json()["detail"]["code"] == "invalid_definition"
    async with _client(session, stranger.id, "admin") as c:
        assert (await c.get(f"{PREFIX}/{rid}")).status_code == 404
        assert (await c.post(f"{PREFIX}/{rid}/run", json={"dry_run": False})).status_code == 404
        assert (await c.get(f"{PREFIX}/")).json()["total"] == 0
