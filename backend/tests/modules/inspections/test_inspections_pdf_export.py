"""PDF export of the inspection log: the file, its escaping and project scoping."""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.inspections.models import QualityInspection
from app.modules.inspections.pdf import MAX_ROWS, render_inspections_pdf
from app.modules.inspections.router import router as inspections_router
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session


def test_pdf_renders_rows_and_escapes_markup() -> None:
    rows = [
        ["INS-001", "<b>Pour</b> & check", "concrete", "A. Inspector", "2026-12-01", "L2", "completed", "pass", "3/1"]
    ]
    assert render_inspections_pdf(rows)[:4] == b"%PDF"


def test_pdf_handles_empty_and_oversized_logs() -> None:
    assert render_inspections_pdf([])[:4] == b"%PDF"
    row = ["INS", "t", "x", "", "", "", "scheduled", "", "0/0"]
    assert render_inspections_pdf([list(row) for _ in range(MAX_ROWS + 5)])[:4] == b"%PDF"


def _app(session, caller: uuid.UUID) -> FastAPI:
    app = FastAPI()
    app.include_router(inspections_router, prefix="/v1/inspections")

    async def _session():
        yield session

    async def _uid() -> str:
        return str(caller)

    async def _payload() -> dict:
        return {"sub": str(caller), "role": "admin", "permissions": []}

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user_id] = _uid
    app.dependency_overrides[get_current_user_payload] = _payload
    return app


@pytest.mark.asyncio
async def test_export_pdf_endpoint_is_project_scoped() -> None:
    async with transactional_session() as s:
        owner = User(email=f"o-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="admin")
        stranger = User(email=f"s-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="editor")
        s.add_all([owner, stranger])
        await s.flush()
        project = Project(name="Insp pdf", owner_id=owner.id, currency="EUR")
        s.add(project)
        await s.flush()
        s.add(
            QualityInspection(
                project_id=project.id, inspection_number="INS-001", title="Pour", inspection_type="concrete_pour"
            )
        )
        await s.commit()
        params = {"project_id": str(project.id)}
        async with AsyncClient(transport=ASGITransport(app=_app(s, owner.id)), base_url="http://test") as c:
            ok = await c.get("/v1/inspections/export/pdf/", params=params)
            assert ok.status_code == 200, ok.text
            assert ok.headers["content-type"] == "application/pdf"
            assert ok.content[:4] == b"%PDF"
        async with AsyncClient(transport=ASGITransport(app=_app(s, stranger.id)), base_url="http://test") as c:
            assert (await c.get("/v1/inspections/export/pdf/", params=params)).status_code == 404
