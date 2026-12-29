# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The bond premium of a change order: previewed from a reviewed rate card, recorded apart from the charge.

The tariff is an illustration, not a real surety rate.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

D = Decimal
TIERS = [
    {"up_to": "100000", "percentage": "2.5"},
    {"up_to": "500000", "percentage": "1.5"},
    {"up_to": "2500000", "percentage": "1"},
    {"up_to": None, "percentage": "0.75"},
]


async def _card(client, h, *, review=True, **kw) -> str:
    body = {
        "name": f"Card {uuid.uuid4().hex[:6]}",
        "source": "Quote",
        "category": "bond",
        "currency": "USD",
        "valid_from": "2026-01-01",
        "bands": TIERS,
        "rounding_step": "1",
        **kw,
    }
    r = await client.post("/api/v1/boq/rate-cards/", json=body, headers=h)
    assert r.status_code == 201, r.text
    if review:
        done = await client.post(f"/api/v1/boq/rate-cards/{r.json()['id']}/review/", json={}, headers=h)
        assert done.status_code == 200, done.text
    return r.json()["id"]


async def _order(client, h, cost: str) -> tuple[str, str]:
    project = await client.post("/api/v1/projects/", json={"name": "Change", "currency": "USD"}, headers=h)
    assert project.status_code == 201, project.text
    pid = project.json()["id"]
    order = await client.post(
        "/api/v1/changeorders/", json={"project_id": pid, "title": "Extra", "cost_impact": cost}, headers=h
    )
    assert order.status_code == 201, order.text
    return pid, f"/api/v1/changeorders/{order.json()['id']}/bond-premium/"


async def _preview(client, h, url, card, original):
    return await client.post(f"{url}preview/", json={"card_id": card, "original_sum": original}, headers=h)


@pytest.mark.asyncio
async def test_preview_record_and_charge(client, admin_auth) -> None:
    _, h = admin_auth
    card = await _card(client, h)
    pid, url = await _order(client, h, "100000")
    bond = await client.post(
        f"/api/v1/guarantees/projects/{pid}/guarantees",
        json={
            "guarantee_type": "payment_performance_bond",
            "amount": "1000000",
            "currency": "USD",
            "status": "issued",
            "premium_estimated": "13500",
        },
        headers=h,
    )
    assert bond.status_code == 201, bond.text

    sources = await client.get(f"/api/v1/guarantees/projects/{pid}/premium-sources", headers=h)
    assert sources.status_code == 200, sources.text
    assert sources.json() == {"items": [], "total": 0, "offset": 0, "limit": 500}

    start = (await client.get(url, headers=h)).json()
    assert D(start["instruments"][0]["amount"]) == D("1000000")
    assert card in [c["id"] for c in start["cards"]]
    assert (start["estimate"], start["actual"]) == (None, None)

    r = await _preview(client, h, url, card, "1000000")
    assert r.status_code == 200, r.text
    out = r.json()
    assert (D(out["original_premium"]), D(out["revised_premium"])) == (D("13500"), D("14500"))
    assert D(out["premium_change"]) == D("1000")
    assert isinstance(out["premium_change"], str) and out["rate_card"]["version"] == 1
    assert (await client.get(url, headers=h)).json()["estimate"] is None  # a preview stores nothing

    body = {"card_id": card, "original_sum": "1000000", "guarantee_id": bond.json()["id"]}
    saved = await client.put(url, json=body, headers=h)
    assert saved.status_code == 200, saved.text
    charged = await client.put(f"{url}actual/", json={"amount": "1150.005"}, headers=h)
    assert D(charged.json()["actual"]) == D("1150.01")
    assert D(charged.json()["estimate"]["premium_change"]) == D("1000")
    # The issued instrument and its own premium are untouched.
    after = await client.get(f"/api/v1/guarantees/projects/{pid}/guarantees/{bond.json()['id']}", headers=h)
    assert D(after.json()["amount"]) == D("1000000") and D(after.json()["premium_estimated"]) == D("13500")

    cleared = (await client.delete(url, headers=h)).json()
    assert cleared["estimate"] is None and D(cleared["actual"]) == D("1150.01")


@pytest.mark.asyncio
async def test_reduction_tier_crossing_minimum_and_rounding(client, admin_auth) -> None:
    _, h = admin_auth
    card = await _card(client, h)
    _pid, down = await _order(client, h, "-600000")
    # 100,000 at 1.5 percent and 500,000 at 1 percent come off.
    assert D((await _preview(client, h, down, card, "1000000")).json()["premium_change"]) == D("-6500")
    assert (await _preview(client, h, down, card, "500000")).status_code == 422

    # 0.50 and 0.50 of a unit: each rounded alone would hide the increment, the difference is rounded once.
    _pid, small = await _order(client, h, "40")
    assert D((await _preview(client, h, small, card, "1000020")).json()["premium_change"]) == D("0")
    _pid, half = await _order(client, h, "50")
    assert D((await _preview(client, h, half, card, "1000020")).json()["premium_change"]) == D("1")

    minimum = await _card(client, h, minimum_amount="3000")
    _pid, inside = await _order(client, h, "10000")
    assert D((await _preview(client, h, inside, minimum, "50000")).json()["premium_change"]) == D("0")


@pytest.mark.asyncio
async def test_only_a_reviewed_card_in_the_same_currency(client, admin_auth) -> None:
    _, h = admin_auth
    _pid, url = await _order(client, h, "100000")
    draft = await _card(client, h, review=False)
    foreign = await _card(client, h, currency="KWD")
    ended = await _card(client, h, valid_to="2026-01-31")
    offered = [c["id"] for c in (await client.get(url, headers=h)).json()["cards"]]
    for card in (draft, foreign, ended):
        assert card not in offered
        assert (await _preview(client, h, url, card, "1000000")).status_code == 409
    assert datetime.now(UTC).year >= 2026
    other_pid, _ = await _order(client, h, "1")
    bond = await client.post(
        f"/api/v1/guarantees/projects/{other_pid}/guarantees",
        json={"guarantee_type": "performance_bond", "amount": "1", "currency": "USD"},
        headers=h,
    )
    card = await _card(client, h)
    r = await client.post(
        f"{url}preview/",
        json={"card_id": card, "original_sum": "1", "guarantee_id": bond.json()["id"]},
        headers=h,
    )
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_another_users_order_is_not_found(client, admin_auth, editor_auth) -> None:
    _, h = admin_auth
    _, stranger = editor_auth
    card = await _card(client, h)
    pid, url = await _order(client, h, "100000")
    body = {"card_id": card, "original_sum": "1000000"}
    for call in (
        client.get(url, headers=stranger),
        client.post(f"{url}preview/", json=body, headers=stranger),
        client.put(url, json=body, headers=stranger),
        client.put(f"{url}actual/", json={"amount": "1"}, headers=stranger),
        client.delete(url, headers=stranger),
        client.get(f"/api/v1/guarantees/projects/{pid}/premium-sources", headers=stranger),
    ):
        assert (await call).status_code == 404
