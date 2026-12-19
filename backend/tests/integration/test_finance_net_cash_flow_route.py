"""The dashboard's net cash flow is cash received less cash paid, read from payment rows."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest_asyncio
from httpx import AsyncClient

from app.main import create_app

pytestmark = __import__("pytest").mark.asyncio


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


@pytest_asyncio.fixture(scope="module")
async def client():
    from httpx import ASGITransport

    app = create_app()
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield ac


@pytest_asyncio.fixture(scope="module")
async def admin(client: AsyncClient) -> dict[str, str]:
    unique = uuid.uuid4().hex[:8]
    email, password = f"cf-{unique}@test.io", f"Cashflow{unique}9"
    reg = await client.post(
        "/api/v1/users/auth/register", json={"email": email, "password": password, "full_name": "Cash Flow"}
    )
    assert reg.status_code == 201, reg.text
    from ._auth_helpers import promote_to_admin

    await promote_to_admin(email)
    data: dict = {}
    for attempt in range(3):
        data = (await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})).json()
        if data.get("access_token"):
            return {"Authorization": f"Bearer {data['access_token']}"}
        await asyncio.sleep(5 * (attempt + 1))
    raise AssertionError(f"login failed: {data}")


async def _invoice(client: AsyncClient, admin: dict[str, str], project_id: str, direction: str) -> str:
    inv = await client.post(
        "/api/v1/finance/",
        json={
            "project_id": project_id,
            "invoice_direction": direction,
            "invoice_date": _today(),
            "currency_code": "EUR",
            "amount_subtotal": "1000.00",
            "amount_total": "1000.00",
        },
        headers=admin,
    )
    assert inv.status_code == 201, inv.text
    return inv.json()["id"]


async def _pay(
    client: AsyncClient, admin: dict[str, str], invoice_id: str, amount: str, *, refund: bool = False
) -> None:
    resp = await client.post(
        "/api/v1/finance/payments/",
        json={
            "invoice_id": invoice_id,
            "payment_date": _today(),
            "amount": amount,
            "currency_code": "EUR",
            "is_refund": refund,
        },
        headers=admin,
    )
    assert resp.status_code == 201, resp.text


async def test_net_cash_flow_counts_payments_not_open_balances(client: AsyncClient, admin: dict[str, str]) -> None:
    project = await client.post(
        "/api/v1/projects/", json={"name": f"Cash flow {uuid.uuid4().hex[:6]}", "currency": "EUR"}, headers=admin
    )
    assert project.status_code == 201, project.text
    project_id = project.json()["id"]
    received = await _invoice(client, admin, project_id, "receivable")
    paid = await _invoice(client, admin, project_id, "payable")
    await _pay(client, admin, received, "400.00")
    await _pay(client, admin, paid, "150.00")
    await _pay(client, admin, paid, "50.00", refund=True)

    dash = await client.get("/api/v1/finance/dashboard/", params={"project_id": project_id}, headers=admin)
    assert dash.status_code == 200, dash.text
    # 400 received, 150 paid of which 50 came back: 300. The open balances
    # (1000 receivable, 1000 payable) would have read 0.
    assert Decimal(str(dash.json()["cash_flow_net"])) == Decimal("300")
