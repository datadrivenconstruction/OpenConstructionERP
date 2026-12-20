"""A dinar amount keeps its fils through the API and the database; a euro amount reads as before.

Money columns are NUMERIC(20, 4) and each stored amount keeps the decimals of its
row's currency, never fewer than two. A KWD invoice, its payment and a KWD
variation order round-trip 1250.125 exactly; a EUR invoice and variation read back
the same strings NUMERIC(18, 2) produced ("100.00", "1.13" for 1.125).
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from decimal import Decimal

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import create_app


@pytest_asyncio.fixture(scope="module")
async def client():
    app = create_app()

    @asynccontextmanager
    async def lifespan_ctx():
        async with app.router.lifespan_context(app):
            yield

    async with lifespan_ctx():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield ac


@pytest_asyncio.fixture(scope="module")
async def auth(client: AsyncClient) -> dict[str, str]:
    unique = uuid.uuid4().hex[:8]
    email = f"money-scale-{unique}@test.io"
    password = f"MoneyScale{unique}9"
    reg = await client.post(
        "/api/v1/users/auth/register",
        json={"email": email, "password": password, "full_name": "Money Scale", "role": "admin"},
    )
    assert reg.status_code == 201, reg.text

    from ._auth_helpers import promote_to_admin

    await promote_to_admin(email)
    resp = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    token = resp.json().get("access_token", "")
    assert token, resp.text
    return {"Authorization": f"Bearer {token}"}


async def _ok(resp, *codes: int) -> dict:
    assert resp.status_code in (codes or (200, 201)), f"{resp.request.method} {resp.request.url}: {resp.text}"
    return resp.json()


# (currency, country, typed subtotal, typed VAT, typed retention, expected strings read back)
CASES = [
    pytest.param(
        "KWD",
        "KW",
        ("1250.125", "62.506", "125.013"),
        {"sub": "1250.125", "vat": "62.506", "ret": "125.013", "total": "1312.631", "paid": "1187.618"},
        id="KWD",
    ),
    pytest.param(
        "EUR",
        "DE",
        ("100", "1.125", "0.5"),
        {"sub": "100.00", "vat": "1.13", "ret": "0.50", "total": "101.13", "paid": "100.63"},
        id="EUR",
    ),
]


@pytest.mark.parametrize(("currency", "country", "typed", "read"), CASES)
async def test_invoice_payment_and_variation_keep_the_currency_decimals(
    client: AsyncClient, auth: dict, currency: str, country: str, typed: tuple[str, str, str], read: dict
) -> None:
    h = auth
    project = await _ok(
        await client.post(
            "/api/v1/projects/",
            json={
                "name": f"Money scale {currency} {uuid.uuid4().hex[:6]}",
                "currency": currency,
                "country_code": country,
            },
            headers=h,
        )
    )
    pid = project["id"]
    sub, vat, ret = typed
    total = str(Decimal(read["sub"]) + Decimal(read["vat"]))

    invoice = await _ok(
        await client.post(
            "/api/v1/finance/invoices/",
            json={
                "project_id": pid,
                "invoice_direction": "receivable",
                "invoice_date": "2026-12-01",
                "currency_code": currency,
                "amount_subtotal": sub,
                "tax_amount": vat,
                "retention_amount": ret,
                "amount_total": total,
            },
            headers=h,
        )
    )
    stored = await _ok(await client.get(f"/api/v1/finance/{invoice['id']}", headers=h))
    assert stored["currency_code"] == currency
    assert stored["amount_subtotal"] == read["sub"]
    assert stored["tax_amount"] == read["vat"]
    assert stored["retention_amount"] == read["ret"]
    assert stored["amount_total"] == read["total"]

    await _ok(await client.post(f"/api/v1/finance/{invoice['id']}/approve/", headers=h))
    payment = await _ok(
        await client.post(
            f"/api/v1/finance/invoices/{invoice['id']}/record-payment/",
            json={"payment_date": "2026-12-15", "currency_code": currency},
            headers=h,
        )
    )
    assert Decimal(payment["amount"]) == Decimal(read["paid"])
    listed = await _ok(await client.get("/api/v1/finance/payments/", params={"invoice_id": invoice["id"]}, headers=h))
    [row] = listed["items"]
    assert row["amount"] == read["paid"]

    vo = await _ok(
        await client.post(
            "/api/v1/variations/variation-orders/",
            json={"project_id": pid, "title": "Slab thickening", "final_cost_impact": sub, "currency": currency},
            headers=h,
        )
    )
    vo = await _ok(await client.get(f"/api/v1/variations/variation-orders/{vo['id']}", headers=h))
    assert vo["final_cost_impact"] == read["sub"]
