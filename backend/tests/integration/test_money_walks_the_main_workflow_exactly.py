"""One amount walks the main workflow and stays exact in yen and in dinar.

Project -> bill with markups -> tender (bid, award) -> contract -> variation
order -> progress claim -> invoice -> payment -> cost report and EVM, all
through the HTTP API. Every amount one module hands to the next is compared
exactly, in a currency without a minor unit (JPY) and one with three (KWD):
the award value is the contract sum, the contract sum plus the completed
variation is the revised sum, the claim's gross less retention is its net due,
the invoice carries that gross, its VAT and its retention, the payment settles
the invoice net and marks it paid, and the finance cost report and the EVM
read the same actual.
The dinar walk is expected to fail where variation and invoice amounts are
stored in two-decimal columns; the marker flips once they keep three.
"""

from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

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
    email = f"money-walk-{unique}@test.io"
    password = f"MoneyWalk{unique}9"
    reg = await client.post(
        "/api/v1/users/auth/register",
        json={"email": email, "password": password, "full_name": "Money Walk", "role": "admin"},
    )
    assert reg.status_code == 201, reg.text

    from ._auth_helpers import promote_to_admin

    await promote_to_admin(email)
    token = ""
    for attempt in range(3):
        resp = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
        token = resp.json().get("access_token", "")
        if token:
            break
        await asyncio.sleep(5 * (attempt + 1))
    assert token, resp.text
    return {"Authorization": f"Bearer {token}"}


@dataclass(frozen=True)
class Walk:
    """The worked numbers of one walk, written as an estimator would type them."""

    currency: str
    country: str
    quantum: Decimal
    classification: dict
    # (description, unit, quantity, estimate rate, bid rate, percent measured this period)
    lines: tuple[tuple[str, str, str, str, str, str], ...]
    overhead_pct: str
    profit_pct: str
    retention_pct: str
    vat_pct: str
    variation: str
    # Amounts stored in two-decimal columns cannot hold a fils yet; checks on them are expected to miss.
    two_decimal_storage_limits: bool = False


YEN = Walk(
    currency="JPY",
    country="JP",
    quantum=Decimal("1"),
    classification={"sekisan": "03-01-01"},
    lines=(
        ("Concrete C30/37 slab", "m3", "125", "18450", "18000", "40"),
        ("Formwork to slab edges", "m2", "340.5", "3275", "3199", "25"),
        ("Reinforcement SD345", "t", "8.2", "152000", "150500", "60"),
    ),
    overhead_pct="8",
    profit_pct="5",
    retention_pct="5",
    vat_pct="10",
    variation="250333",
)

DINAR = Walk(
    currency="KWD",
    country="KW",
    quantum=Decimal("0.001"),
    classification={},
    lines=(
        ("Concrete C30/37 slab", "m3", "125", "43.125", "42.375", "40"),
        ("Formwork to slab edges", "m2", "340.5", "6.250", "6.125", "25"),
        ("Reinforcement B500B", "t", "8.2", "289.500", "287.125", "60"),
    ),
    overhead_pct="8",
    profit_pct="5",
    retention_pct="10",
    vat_pct="5",
    variation="1250.125",
    two_decimal_storage_limits=True,
)

ZERO = Decimal("0")


def D(value: object) -> Decimal:  # noqa: N802
    return Decimal(str(value))


async def _ok(resp, *codes: int) -> dict:
    assert resp.status_code in (codes or (200, 201)), f"{resp.request.method} {resp.request.url}: {resp.text}"
    return resp.json()


async def _poll(fetch, ready, what: str):
    value = None
    for _ in range(300):
        value = await fetch()
        if ready(value):
            return value
        await asyncio.sleep(0.1)
    raise AssertionError(f"{what} never arrived: {value}")


class Ledger:
    """Every comparison of the walk, so one run names every amount that drifted, not just the first."""

    def __init__(self, walk: Walk) -> None:
        self.walk = walk
        self.misses: list[str] = []
        self.limited: list[str] = []

    def q(self, value: Decimal) -> Decimal:
        return value.quantize(self.walk.quantum, rounding=ROUND_HALF_UP)

    def same(self, what: str, got: object, expected: Decimal, *, storage_limited: bool = False) -> None:
        got_d = D(got) if got is not None else None
        exact = got_d is not None and got_d == expected and got_d == self.q(got_d)
        if exact:
            return
        line = f"{what}: got {got}, expected {expected}"
        if storage_limited and self.walk.two_decimal_storage_limits:
            self.limited.append(line)
        else:
            self.misses.append(line)

    def verdict(self) -> None:
        assert not self.misses, "amounts drifted between modules:\n" + "\n".join(self.misses)
        if self.walk.two_decimal_storage_limits:
            assert self.limited, "three-decimal amounts now survive storage: drop two_decimal_storage_limits"
            pytest.xfail("variation and invoice amounts are stored at two decimals:\n" + "\n".join(self.limited))


@pytest.mark.parametrize("walk", [YEN, DINAR], ids=["JPY", "KWD"])
async def test_one_amount_walks_the_main_workflow_exactly(client: AsyncClient, auth: dict, walk: Walk) -> None:
    h = auth
    book = Ledger(walk)
    q = book.q
    project = await _ok(
        await client.post(
            "/api/v1/projects/",
            json={
                "name": f"Money walk {walk.currency} {uuid.uuid4().hex[:6]}",
                "currency": walk.currency,
                "country_code": walk.country,
            },
            headers=h,
        )
    )
    pid = project["id"]

    # ── Bill with markups ──────────────────────────────────────────────────
    boq = await _ok(await client.post("/api/v1/boq/boqs/", json={"project_id": pid, "name": "Shell"}, headers=h))
    positions = []
    for i, (desc, unit, qty, rate, _bid, _pct) in enumerate(walk.lines, start=1):
        positions.append(
            await _ok(
                await client.post(
                    f"/api/v1/boq/boqs/{boq['id']}/positions/",
                    json={
                        "boq_id": boq["id"],
                        "ordinal": f"01.{i:03d}",
                        "description": desc,
                        "unit": unit,
                        "quantity": qty,
                        "unit_rate": rate,
                        "classification": walk.classification,
                    },
                    headers=h,
                )
            )
        )
    for order, (name, pct, apply_to) in enumerate(
        (("Site overhead", walk.overhead_pct, "direct_cost"), ("Profit", walk.profit_pct, "cumulative"))
    ):
        await _ok(
            await client.post(
                f"/api/v1/boq/boqs/{boq['id']}/markups/",
                json={"name": name, "percentage": pct, "apply_to": apply_to, "sort_order": order},
                headers=h,
            )
        )
    direct = sum((D(ln[2]) * D(ln[3]) for ln in walk.lines), ZERO)
    overhead = direct * D(walk.overhead_pct) / 100
    profit = (direct + overhead) * D(walk.profit_pct) / 100
    bill = await _ok(await client.get(f"/api/v1/boq/boqs/{boq['id']}/structured/", headers=h))
    book.same("bill direct cost", bill["direct_cost"], q(direct))
    book.same("bill overhead", bill["markups"][0]["amount"], q(overhead))
    book.same("bill profit", bill["markups"][1]["amount"], q(profit))
    book.same("bill net total", bill["net_total"], q(direct + overhead + profit))
    lineage = await _ok(await client.get(f"/api/v1/boq/boqs/{boq['id']}/revisions/", headers=h))
    book.same("bill total in its revision list", lineage["revisions"][0]["grand_total"], q(direct + overhead + profit))

    # ── Tender: package, bid, award ───────────────────────────────────────
    package = await _ok(
        await client.post(
            "/api/v1/tendering/packages/from-boq/",
            json={"project_id": pid, "boq_id": boq["id"], "package_name": "Shell works"},
            headers=h,
        )
    )
    offer = sum((D(ln[2]) * D(ln[4]) for ln in walk.lines), ZERO)
    bid = await _ok(
        await client.post(
            f"/api/v1/tendering/packages/{package['id']}/bids/",
            json={
                "company_name": "Shell Builders",
                "contact_email": "bids@shell-builders.test",
                "total_amount": str(offer),
                "status": "submitted",
                "line_items": [
                    {"position_id": p["id"], "description": ln[0], "unit": ln[1], "quantity": ln[2], "unit_rate": ln[4]}
                    for p, ln in zip(positions, walk.lines, strict=True)
                ],
            },
            headers=h,
        )
    )
    assert bid["currency"] == walk.currency, "a bid without a currency is priced in the project's"
    await _ok(
        await client.post(
            f"/api/v1/tendering/packages/{package['id']}/apply-winner/", params={"bid_id": bid["id"]}, headers=h
        )
    )
    award_sum = q(offer)

    async def _contracts():
        body = await _ok(await client.get("/api/v1/contracts/contracts/", params={"project_id": pid}, headers=h))
        return body["items"]

    [contract] = await _poll(_contracts, lambda items: len(items) == 1, "the contract the award drafts")
    cid = contract["id"]
    assert contract["currency"] == walk.currency
    book.same("contract sum = award", contract["total_value"], award_sum)
    body = await _ok(await client.get(f"/api/v1/contracts/contracts/{cid}/lines", headers=h))
    lines = body["items"] if isinstance(body, dict) else body
    for ln in lines:
        book.same(f"contract line {ln['description']}", ln["total_value"], q(D(ln["total_value"])))
    book.same("contract lines add up", sum((D(ln["total_value"]) for ln in lines), ZERO), award_sum)

    await _ok(
        await client.patch(
            f"/api/v1/contracts/contracts/{cid}",
            json={
                "retention_percent": walk.retention_pct,
                "metadata": {**(contract.get("metadata") or {}), "einvoice": {"vat_rate": walk.vat_pct}},
            },
            headers=h,
        )
    )
    signed = await _ok(await client.post(f"/api/v1/contracts/contracts/{cid}/sign", headers=h))
    assert signed["status"] == "active", signed
    book.same("original contract sum", signed["original_contract_value"], award_sum)

    # ── A completed variation order moves the contract sum once ───────────
    vo = await _ok(
        await client.post(
            "/api/v1/variations/variation-orders/",
            json={
                "project_id": pid,
                "title": "Extra slab thickening",
                "final_cost_impact": walk.variation,
                "currency": walk.currency,
                "affected_contract_id": cid,
                "status": "issued",
            },
            headers=h,
        )
    )
    book.same("variation value", vo["final_cost_impact"], D(walk.variation), storage_limited=True)
    for step in ("start", "complete"):
        vo = await _ok(await client.post(f"/api/v1/variations/variation-orders/{vo['id']}/{step}", headers=h))

    async def _contract():
        return await _ok(await client.get(f"/api/v1/contracts/contracts/{cid}", headers=h))

    contract = await _poll(_contract, lambda c: D(c["total_value"]) != award_sum, "the revised contract sum")
    book.same("revised sum", contract["total_value"], award_sum + D(walk.variation), storage_limited=True)
    book.same("original sum after the variation", contract["original_contract_value"], award_sum)

    # ── Progress claim, measured against the contract rates ───────────────
    claim = await _ok(
        await client.post(
            "/api/v1/contracts/progress-claims/",
            json={
                "contract_id": cid,
                "period_start": "2026-11-01",
                "period_end": "2026-11-30",
                "claim_date": "2026-11-30",
                "currency": walk.currency,
            },
            headers=h,
        )
    )
    by_desc = {ln["description"]: ln for ln in lines}
    measured = {by_desc[ln[0]]["id"]: str(D(ln[2]) * D(ln[5]) / 100) for ln in walk.lines}
    work = (
        {"measurements": measured}
        if contract["contract_type"] == "unit_price"
        else {"completion": {by_desc[ln[0]]["id"]: ln[5] for ln in walk.lines}}
    )
    claim = await _ok(
        await client.post(f"/api/v1/contracts/progress-claims/{claim['id']}/auto-generate", json=work, headers=h)
    )
    gross = sum((q(D(measured[by_desc[ln[0]]["id"]]) * D(ln[4])) for ln in walk.lines), ZERO)
    retention = q(gross * D(walk.retention_pct) / 100)
    for step in ("submit", "approve"):
        claim = await _ok(await client.post(f"/api/v1/contracts/progress-claims/{claim['id']}/{step}", headers=h))
    # Nobody has valued a line yet, so the certifier is asked what the certificate rests on.
    certify = f"/api/v1/contracts/progress-claims/{claim['id']}/certify"
    asked = await client.post(certify, headers=h)
    assert asked.status_code == 422, asked.text
    assert asked.json()["detail"]["error"] == "certified_valuation_open"
    assert "submitted_quantities" in asked.json()["detail"]["choices"]
    claim = await _ok(await client.post(certify, json={"valuation_basis": "submitted_quantities"}, headers=h))
    assert claim["status"] == "certified"
    book.same("claim gross", claim["gross_amount"], gross)
    book.same("claim retention", claim["retention_amount"], retention)
    book.same("claim net due", claim["net_due"], gross - retention)

    # ── Invoice from the certified claim, then the payment ────────────────
    invoice = await _ok(
        await client.post("/api/v1/finance/invoices/from-claim/", json={"claim_id": claim["id"]}, headers=h)
    )
    # Certifying also raises the invoice from a handler; the two must meet on one invoice.
    claim_invoices = await _ok(await client.get("/api/v1/finance/invoices/", params={"project_id": pid}, headers=h))
    assert [i["id"] for i in claim_invoices["items"]] == [invoice["id"]], "one claim, one invoice"
    vat = q(gross * D(walk.vat_pct) / 100)
    assert invoice["currency_code"] == walk.currency
    book.same("invoice net", invoice["amount_subtotal"], gross, storage_limited=True)
    book.same("invoice VAT", invoice["tax_amount"], vat, storage_limited=True)
    book.same("invoice gross", invoice["amount_total"], gross + vat, storage_limited=True)
    book.same("invoice retention", invoice["retention_amount"], retention, storage_limited=True)
    await _ok(await client.post(f"/api/v1/finance/{invoice['id']}/approve/", headers=h))
    payment = await _ok(
        await client.post(
            f"/api/v1/finance/invoices/{invoice['id']}/record-payment/",
            json={"payment_date": "2026-12-15", "currency_code": walk.currency},
            headers=h,
        )
    )
    book.same("payment", payment["amount"], gross + vat - retention, storage_limited=True)
    # Cash plus the retention held settles the invoice: it is paid, and paying it books the cost.
    invoice = await _ok(await client.get(f"/api/v1/finance/{invoice['id']}", headers=h))
    assert invoice["status"] == "paid", invoice["status"]

    # ── The cost report reads the same actual and the same cash ───────────
    report = await _ok(await client.get("/api/v1/finance/dashboard/", params={"project_id": pid}, headers=h))
    assert report["currency"] == walk.currency
    book.same("cost report invoiced", report["total_invoiced"], gross, storage_limited=True)
    book.same("cost report actual", report["total_actual"], gross, storage_limited=True)
    book.same("cost report paid", report["total_paid"], gross + vat - retention, storage_limited=True)
    book.same("cost report still payable", report["total_payable"], ZERO)

    # ── EVM reads the actual the cost report reads ────────────────────────
    evm = await _ok(await client.get(f"/api/v1/costmodel/projects/{pid}/5d/evm/", headers=h))
    assert evm["currency"] == walk.currency
    book.same("EVM actual cost", evm["ac"], D(report["total_actual"]))
    book.same("EVM actual cost = claim gross", evm["ac"], gross, storage_limited=True)
    book.verdict()
