# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A bill split into trades: one X83 out per package, X84 offers back by item number, then the price mirror.

DOMAIN worked example: a bill with an earthworks and a concrete trade is split
into two packages. Each package's X83 carries only its own items. Three firms
return an X84 for the earthworks package; the third is far above the others, and
the price mirror says so, with the lowest and median price of every line.

Run:
    cd backend
    python -m pytest tests/modules/tendering/test_split_package_round_trip.py -q
"""

from __future__ import annotations

import re
import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

TRADES = [
    ("01", "Earthworks", [("0010", "100", "m3", "Excavate trench"), ("0020", "50", "m3", "Backfill")]),
    ("02", "Concrete", [("0010", "30", "m3", "Pour footing")]),
]


def _gaeb(dp: str, trades: list, prices: dict[str, str] | None = None, *, only: str | None = None) -> bytes:
    cats = ""
    for cat, label, items in trades:
        if only and cat != only:
            continue
        rows = "".join(
            f'<Item RNoPart="{rno}"><Qty>{qty}</Qty><QU>{unit}</QU>'
            + (f"<UP>{prices[f'{cat}.{rno}']}</UP>" if prices and f"{cat}.{rno}" in prices else "")
            + f"<Description><CompleteText><OutlineText><OutlTxt><TextOutlTxt><p><span>{text}</span></p>"
            "</TextOutlTxt></OutlTxt></OutlineText></CompleteText></Description></Item>"
            for rno, qty, unit, text in items
        )
        cats += (
            f'<BoQCtgy RNoPart="{cat}"><LblTx><p><span>{label}</span></p></LblTx>'
            f"<BoQBody><Itemlist>{rows}</Itemlist></BoQBody></BoQCtgy>"
        )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<GAEB xmlns="http://www.gaeb.de/GAEB_DA_XML/DA{dp}/3.3"><GAEBInfo><Version>3.3</Version></GAEBInfo>'
        f"<Award><DP>{dp}</DP><AwardInfo><Cur>EUR</Cur></AwardInfo><BoQ><BoQInfo>"
        "<BoQBkdn><Type>BoQLevel</Type><Length>2</Length><Num>Yes</Num></BoQBkdn>"
        "<BoQBkdn><Type>Item</Type><Length>4</Length><Num>Yes</Num></BoQBkdn></BoQInfo>"
        f"<BoQBody>{cats}</BoQBody></BoQ></Award></GAEB>"
    )
    return xml.encode()


@pytest_asyncio.fixture(scope="module")
async def client():
    from app.config import get_settings

    get_settings.cache_clear()
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        from app.database import Base, engine

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield ac


@pytest_asyncio.fixture(scope="module")
async def staff(client: AsyncClient) -> dict[str, str]:
    from sqlalchemy import update

    from app.database import async_session_factory
    from app.modules.users.models import User

    tag = uuid.uuid4().hex[:8]
    email, password = f"awx-{tag}@test.io", f"AwardExch{tag}9"
    await client.post(
        "/api/v1/users/auth/register",
        json={"email": email, "password": password, "full_name": f"Award {tag}", "role": "admin"},
    )
    async with async_session_factory() as session:
        await session.execute(update(User).where(User.email == email.lower()).values(role="admin", is_active=True))
        await session.commit()
    login = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


async def _split_bill(client: AsyncClient, staff: dict[str, str]) -> list[dict]:
    project = await client.post(
        "/api/v1/projects/", json={"name": "Split trip", "currency": "EUR", "locale": "de"}, headers=staff
    )
    project_id = project.json()["id"]
    boq = await client.post("/api/v1/boq/boqs/", json={"project_id": project_id, "name": "Bill"}, headers=staff)
    boq_id = boq.json()["id"]
    imported = await client.post(
        f"/api/v1/boq/boqs/{boq_id}/import/gaeb/",
        files={"file": ("tender.X83", _gaeb("83", TRADES), "application/xml")},
        headers=staff,
    )
    assert imported.status_code in (200, 201), imported.text
    split = await client.post(
        "/api/v1/tendering/packages/split-boq/",
        json={"project_id": project_id, "boq_id": boq_id},
        headers=staff,
    )
    assert split.status_code == 201, split.text
    return sorted(split.json(), key=lambda p: p["name"])


async def test_each_package_x83_carries_only_its_trade_and_the_x84_comes_back_by_item_number(client, staff):
    packages = await _split_bill(client, staff)
    assert len(packages) == 2
    earth = next(p for p in packages if "Earth" in p["name"])
    x83 = await client.get(f"/api/v1/tendering/packages/{earth['id']}/export/gaeb-x83/", headers=staff)
    assert x83.status_code == 200, x83.text
    assert "Excavate trench" in x83.text and "Backfill" in x83.text
    assert "Pour footing" not in x83.text
    assert "<DP>83</DP>" in x83.text
    assert not re.search(r"<UP>|<IT>", x83.text)

    prices = {"01.0010": "10.00", "01.0020": "5.00"}
    offer = _gaeb("84", TRADES, prices, only="01")
    bid = await client.post(
        f"/api/v1/tendering/packages/{earth['id']}/bids/import-x84/",
        files={"file": ("offer.X84", offer, "application/xml")},
        data={"company_name": "Tiefbau Nord"},
        headers=staff,
    )
    assert bid.status_code == 201, bid.text
    assert Decimal(str(bid.json()["total_amount"])) == Decimal("1250.00")

    # An offer over the other trade does not fit this package.
    wrong = await client.post(
        f"/api/v1/tendering/packages/{earth['id']}/bids/import-x84/",
        files={"file": ("offer.X84", _gaeb("84", TRADES, {"02.0010": "300"}, only="02"), "application/xml")},
        data={"company_name": "Wrong trade"},
        headers=staff,
    )
    assert wrong.status_code >= 400


async def test_the_price_mirror_shows_min_median_and_the_outlier(client, staff):
    packages = await _split_bill(client, staff)
    earth = next(p for p in packages if "Earth" in p["name"])
    for firm, up1, up2 in (("A", "10.00", "5.00"), ("B", "10.50", "5.20"), ("C", "20.00", "5.10")):
        r = await client.post(
            f"/api/v1/tendering/packages/{earth['id']}/bids/import-x84/",
            files={
                "file": ("o.X84", _gaeb("84", TRADES, {"01.0010": up1, "01.0020": up2}, only="01"), "application/xml")
            },
            data={"company_name": f"Firm {firm}"},
            headers=staff,
        )
        assert r.status_code == 201, r.text

    resp = await client.get(
        f"/api/v1/tendering/packages/{earth['id']}/price-mirror/", params={"validate": "true"}, headers=staff
    )
    assert resp.status_code == 200, resp.text
    mirror = resp.json()
    assert {b["company_name"] for b in mirror["bidders"]} == {"Firm A", "Firm B", "Firm C"}
    first = next(r for r in mirror["rows"] if r["ordinal"].endswith("0010"))
    assert Decimal(first["min_rate"]) == Decimal("10.0")
    assert Decimal(first["median_rate"]) == Decimal("10.5")
    flags = {c["bid_id"]: c["flag"] for c in first["bids"]}
    by_name = {b["company_name"]: b["bid_id"] for b in mirror["bidders"]}
    assert flags[by_name["Firm C"]] == "high"
    assert flags[by_name["Firm A"]] is None
    assert mirror["totals"]["outliers"] == 1
    failed = {v["rule_id"] for v in mirror["validation"] if not v["passed"]}
    assert failed == {"tendering_price_mirror.no_outlier_prices"}
