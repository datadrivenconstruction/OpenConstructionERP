# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""Confirm booking on a reviewed capture: cleared optional fields never answer 500.

Runs through the real router on PostgreSQL so the whole code path (validation, cost-line lookup,
order check, duplicate check) is exercised the way the Invoice inbox calls it.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.finance.router import router as finance_router
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator:
    async with transactional_session() as s:
        yield s


async def _owner_and_project(session) -> tuple[str, uuid.UUID]:
    user = User(email=f"u{uuid.uuid4().hex[:8]}@example.com", hashed_password="x")
    session.add(user)
    await session.flush()
    project = Project(name="Inbox project", owner_id=user.id)
    session.add(project)
    await session.flush()
    return str(user.id), project.id


def _app(db_session, caller_id: str) -> FastAPI:
    app = FastAPI()
    app.include_router(finance_router, prefix="/api/v1/finance")

    async def _session():
        yield db_session

    async def _user() -> str:
        return caller_id

    async def _payload() -> dict:
        return {"sub": caller_id, "role": "admin", "permissions": []}

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user_id] = _user
    app.dependency_overrides[get_current_user_payload] = _payload
    return app


async def _call(app: FastAPI, method: str, url: str, **kw) -> httpx.Response:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, url, **kw)


async def _reviewed_capture(app: FastAPI, project_id: uuid.UUID) -> str:
    base = "/api/v1/finance/inbox"
    created = await _call(
        app,
        "POST",
        f"{base}/manual",
        json={
            "project_id": str(project_id),
            "supplier_name": "Acme Supply",
            "invoice_number": "INV-77",
            "invoice_date": "2026-11-03",
            "currency_code": "EUR",
            "amount_net": "124.59",
            "amount_tax": "0",
            "amount_gross": "124.59",
            "po_reference": "PO-001",
        },
    )
    assert created.status_code in (200, 201), created.text
    capture_id = created.json()["id"]
    saved = await _call(app, "PATCH", f"{base}/{capture_id}", json={"currency_code": "USD", "po_reference": ""})
    assert saved.status_code == 200, saved.text
    return capture_id


@pytest.mark.parametrize(
    "booking",
    [
        {"expense_account": "5900", "payable_account": "2000", "tax_account": None, "cost_code": None},
        {"expense_account": "5100", "payable_account": "2000", "tax_account": "", "cost_code": ""},
        {"expense_account": "5900", "payable_account": "2000"},
    ],
)
async def test_confirm_booking_with_cleared_fields_moves_to_coded(db_session, booking) -> None:
    caller, project_id = await _owner_and_project(db_session)
    app = _app(db_session, caller)
    capture_id = await _reviewed_capture(app, project_id)
    resp = await _call(app, "POST", f"/api/v1/finance/inbox/{capture_id}/code", json=booking)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "coded"
    assert body["po_reference"] in (None, "")


async def test_capture_without_currency_takes_the_project_currency(db_session) -> None:
    caller, project_id = await _owner_and_project(db_session)
    project = await db_session.get(Project, project_id)
    project.currency = "USD"
    await db_session.flush()
    app = _app(db_session, caller)
    created = await _call(
        app,
        "POST",
        "/api/v1/finance/inbox/manual",
        json={"project_id": str(project_id), "supplier_name": "Acme Supply", "amount_net": "10", "amount_gross": "10"},
    )
    assert created.status_code in (200, 201), created.text
    assert created.json()["currency_code"] == "USD"
