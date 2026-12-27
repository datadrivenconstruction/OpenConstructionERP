# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Rate cards and charges on the final price, through the API.

Draft -> review -> apply; the bill keeps the card's name, version and source;
the structured bill, the offer-style embedded bill, the list total and the cost
plan show one figure; the tariff is an illustration, not a real surety rate.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import create_app

TARIFF = json.loads((Path(__file__).parents[1] / "fixtures" / "final_price_vectors.json").read_text("utf-8"))["tariff"]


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


async def _auth(client: AsyncClient, role: str = "admin") -> dict[str, str]:
    from sqlalchemy import update as sa_update

    from app.database import async_session_factory
    from app.modules.users.models import User

    unique = uuid.uuid4().hex[:8]
    email, password = f"card-{unique}@test.io", f"CardT{unique}9!"
    reg = await client.post(
        "/api/v1/users/auth/register", json={"email": email, "password": password, "full_name": "Card Tester"}
    )
    assert reg.status_code == 201, reg.text
    async with async_session_factory() as session:
        await session.execute(sa_update(User).where(User.email == email).values(role=role, is_active=True))
        await session.commit()
    for _ in range(2):
        resp = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
        if resp.json().get("access_token"):
            return {"Authorization": f"Bearer {resp.json()['access_token']}"}
        await asyncio.sleep(2)
    raise AssertionError(resp.text)


async def _bill(client: AsyncClient, auth: dict[str, str], currency: str = "USD") -> str:
    project = await client.post("/api/v1/projects/", json={"name": "Bond", "currency": currency}, headers=auth)
    assert project.status_code == 201, project.text
    boq = await client.post(
        "/api/v1/boq/boqs/", json={"project_id": project.json()["id"], "name": "Bond bill"}, headers=auth
    )
    boq_id = boq.json()["id"]
    line = await client.post(
        f"/api/v1/boq/boqs/{boq_id}/positions/",
        json={
            "boq_id": boq_id,
            "ordinal": "1",
            "description": "Works",
            "unit": "m",
            "quantity": 1000,
            "unit_rate": 1000,
        },
        headers=auth,
    )
    assert line.status_code == 201, line.text
    return boq_id


def _card(**changes: object) -> dict[str, object]:
    return {
        "name": "Performance bond",
        "issuer": "Example Surety",
        "source": "Offer letter 12",
        "currency": "USD",
        "valid_from": "2026-01-01",
        "bands": TARIFF,
        "rounding_step": "1",
        **changes,
    }


@pytest.mark.asyncio
async def test_from_card_to_one_total_everywhere(client: AsyncClient) -> None:
    auth = await _auth(client)
    boq_id = await _bill(client, auth)
    base = f"/api/v1/boq/boqs/{boq_id}"

    card = (await client.post("/api/v1/boq/rate-cards/", json=_card(), headers=auth)).json()
    refused = await client.post(f"{base}/markups/from-rate-card/", json={"card_id": card["id"]}, headers=auth)
    assert refused.status_code == 409, refused.text  # a draft prices nothing

    reviewed = await client.post(f"/api/v1/boq/rate-cards/{card['id']}/review/", headers=auth)
    assert reviewed.status_code == 200, reviewed.text
    edit = await client.put(f"/api/v1/boq/rate-cards/{card['id']}", json=_card(name="x"), headers=auth)
    assert edit.status_code == 409

    applied = await client.post(f"{base}/markups/from-rate-card/", json={"card_id": card["id"]}, headers=auth)
    assert applied.status_code == 201, applied.text
    bond = applied.json()
    assert bond["metadata"]["rate_card"]["version"] == 1
    assert bond["metadata"]["rate_card"]["source"] == "Offer letter 12"

    for name, percentage in (("Levy", 5), ("Revenue tax", 0.5)):
        added = await client.post(
            f"{base}/markups/",
            json={"name": name, "category": "other", "percentage": percentage, "apply_to": "final_price"},
            headers=auth,
        )
        assert added.status_code == 201, added.text

    bill = (await client.get(f"{base}/structured/", headers=auth)).json()
    assert Decimal(str(bill["grand_total"])) == Decimal("1073262.43")
    assert {m["name"]: Decimal(m["amount"]) for m in bill["markups"]} == {
        "Performance bond": Decimal("14233"),
        "Levy": Decimal("53663.12"),
        "Revenue tax": Decimal("5366.31"),
    }
    assert {Decimal(m["base"]) for m in bill["markups"]} == {Decimal("1073262.43")}

    # A template carries the tiers, and names the card only while they are the card's.
    made = await client.post(
        "/api/v1/boq/boqs/templates/from-boq/", json={"boq_id": boq_id, "include_markups": True}, headers=auth
    )
    assert made.status_code == 201, made.text
    template = made.json()

    async def from_template() -> dict[str, object]:
        body = {"template_id": template["id"], "project_id": bill["project_id"]}
        copy = await client.post("/api/v1/boq/boqs/from-template/", json=body, headers=auth)
        assert copy.status_code == 201, copy.text
        rows = (await client.get(f"/api/v1/boq/boqs/{copy.json()['id']}/structured/", headers=auth)).json()["markups"]
        return next(m["metadata"] for m in rows if m["name"] == "Performance bond")

    assert (await from_template())["rate_card"]["card_id"] == card["id"]
    template["markups"][0]["metadata"]["bands"][0]["percentage"] = "9"
    saved = await client.put(f"/api/v1/boq/boqs/templates/{template['id']}/", json=template, headers=auth)
    assert saved.status_code == 200, saved.text
    altered = await from_template()
    assert altered["bands"][0]["percentage"] == "9"
    assert "rate_card" not in altered

    # Changing the rates by hand drops the source; sending one does not forge it.
    patched = await client.patch(
        f"{base}/markups/{bond['id']}",
        json={"metadata": {"rounding_step": "10", "rate_card": {"name": "forged"}}},
        headers=auth,
    )
    assert patched.status_code == 200, patched.text
    assert "rate_card" not in patched.json()["metadata"]


@pytest.mark.asyncio
async def test_lines_that_cannot_be_priced_are_refused(client: AsyncClient) -> None:
    auth = await _auth(client)
    base = f"/api/v1/boq/boqs/{await _bill(client, auth)}"

    async def add(**body: object) -> int:
        line = {"name": "x", "category": "other", "percentage": 60, "apply_to": "final_price", **body}
        return (await client.post(f"{base}/markups/", json=line, headers=auth)).status_code

    assert await add(category="tax") == 422
    assert await add(markup_type="fixed", fixed_amount="5") == 422
    assert await add(metadata={"rounding_step": "-1"}) == 422
    assert await add() == 201
    assert await add(percentage=40) == 422  # one hundred per cent together
    assert await add(percentage=39) == 201


@pytest.mark.asyncio
async def test_versions_follow_their_dates(client: AsyncClient) -> None:
    auth = await _auth(client)
    first = (await client.post("/api/v1/boq/rate-cards/", json=_card(), headers=auth)).json()
    await client.post(f"/api/v1/boq/rate-cards/{first['id']}/review/", headers=auth)
    second = await client.post(
        f"/api/v1/boq/rate-cards/{first['id']}/versions/", json={"valid_from": "2026-07-01"}, headers=auth
    )
    assert second.status_code == 201, second.text
    assert (second.json()["version"], second.json()["status"]) == (2, "draft")
    await client.post(f"/api/v1/boq/rate-cards/{second.json()['id']}/review/", headers=auth)

    async def current(day: str) -> set[int]:
        rows = (await client.get("/api/v1/boq/rate-cards/", params={"on_date": day}, headers=auth)).json()["items"]
        return {r["version"] for r in rows if r["in_force"] and r["family_id"] == first["family_id"]}

    assert await current("2025-12-31") == set()
    assert await current("2026-06-30") == {1}
    assert await current("2026-07-01") == {2}

    twin = await client.post(
        f"/api/v1/boq/rate-cards/{first['id']}/versions/", json={"valid_from": "2026-07-01"}, headers=auth
    )
    clash = await client.post(f"/api/v1/boq/rate-cards/{twin.json()['id']}/review/", headers=auth)
    assert clash.status_code == 409


@pytest.mark.asyncio
async def test_review_needs_a_source_and_the_right_role(client: AsyncClient) -> None:
    auth = await _auth(client)
    card = (await client.post("/api/v1/boq/rate-cards/", json=_card(source=""), headers=auth)).json()
    assert (await client.post(f"/api/v1/boq/rate-cards/{card['id']}/review/", headers=auth)).status_code == 422

    editor = await _auth(client, "editor")
    listed = (await client.get("/api/v1/boq/rate-cards/", headers=editor)).json()
    assert (listed["can_edit"], listed["can_review"]) == (True, False)
    assert (await client.post(f"/api/v1/boq/rate-cards/{card['id']}/review/", headers=editor)).status_code == 403


@pytest.mark.asyncio
async def test_a_card_in_another_currency_or_on_a_strangers_bill_is_refused(client: AsyncClient) -> None:
    auth = await _auth(client)
    card = (await client.post("/api/v1/boq/rate-cards/", json=_card(currency="EUR"), headers=auth)).json()
    await client.post(f"/api/v1/boq/rate-cards/{card['id']}/review/", headers=auth)
    boq_id = await _bill(client, auth)
    url = f"/api/v1/boq/boqs/{boq_id}/markups/from-rate-card/"

    assert (await client.post(url, json={"card_id": card["id"]}, headers=auth)).status_code == 409
    stranger = await _auth(client, "editor")
    assert (await client.post(url, json={"card_id": card["id"]}, headers=stranger)).status_code == 404


@pytest.mark.asyncio
async def test_an_ended_card_is_not_applied(client: AsyncClient) -> None:
    auth = await _auth(client)
    yesterday = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
    card = (
        await client.post(
            "/api/v1/boq/rate-cards/", json=_card(valid_from="2020-01-01", valid_to=yesterday), headers=auth
        )
    ).json()
    await client.post(f"/api/v1/boq/rate-cards/{card['id']}/review/", headers=auth)
    boq_id = await _bill(client, auth)
    late = await client.post(
        f"/api/v1/boq/boqs/{boq_id}/markups/from-rate-card/", json={"card_id": card["id"]}, headers=auth
    )
    assert late.status_code == 409
