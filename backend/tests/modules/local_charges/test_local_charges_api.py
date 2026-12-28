# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Local-charges HTTP API: versions, review, roles, saved results, the pack reading the table.

Every place, ordinance and rate is invented. Each test uses its own country code, because the
rules are company-wide and the module shares one database.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

pytestmark = pytest.mark.tenant_isolation

BASE = "/api/v1/local-charges"
ON = "2026-06-01"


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


async def _user(client: AsyncClient, role: str) -> dict:
    from sqlalchemy import update

    from app.database import async_session_factory
    from app.modules.users.models import User

    email = f"lc-{role}-{uuid.uuid4().hex[:8]}@local-charges.io"
    password = f"LocCharge{uuid.uuid4().hex[:6]}9"
    reg = await client.post(
        "/api/v1/users/auth/register", json={"email": email, "password": password, "full_name": f"Test {role}"}
    )
    assert reg.status_code in (200, 201), reg.text
    async with async_session_factory() as s:
        await s.execute(update(User).where(User.email == email).values(is_active=True, role=role))
        await s.commit()
    login = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    me = await client.get("/api/v1/users/me/", headers=headers)
    return {"headers": headers, "id": me.json()["id"]}


@pytest_asyncio.fixture(scope="module")
async def users(client: AsyncClient) -> dict:
    return {role: await _user(client, role) for role in ("viewer", "editor", "manager", "admin")}


def _body(country: str, /, **over: object) -> dict:
    return {
        "country": country,
        "region": "North",
        "municipality": "Exampleton",
        "charge_name": "Building levy",
        "base": "construction_cost",
        "currency": "EUR",
        "method": "marginal",
        "brackets": [{"up_to": "15000000", "rate_pct": "5"}, {"up_to": None, "rate_pct": "7"}],
        "valid_from": "2026-01-01",
        "source_title": "Test ordinance 1",
        **over,
    }


def _content(**over: object) -> dict:
    body = _body("QQ", **over)
    return {k: v for k, v in body.items() if k not in ("country", "region", "municipality", "charge_name")}


async def _post(client: AsyncClient, user: dict, path: str, body: dict | None = None, expect: int = 200) -> dict:
    res = await client.post(f"{BASE}{path}", json=body, headers=user["headers"])
    assert res.status_code == expect, res.text
    return res.json()


async def _calc(client: AsyncClient, user: dict, country: str, **over: object) -> dict:
    body = {
        "country": country,
        "region": "North",
        "municipality": "exampleton",
        "on": ON,
        "currency": "EUR",
        "bases": {"construction_cost": "18000000"},
        **over,
    }
    return await _post(client, user, "/calculate", body)


async def test_enter_review_and_calculate(client: AsyncClient, users: dict) -> None:
    rule = await _post(client, users["editor"], "/charges/", _body("QA"), 201)
    assert (rule["version"], rule["charge_code"], rule["reviewed_at"]) == (1, "building_levy", None)

    before = await _calc(client, users["viewer"], "QA")
    assert (before["charges"][0]["status"], before["charges"][0]["amount"]) == ("provisional", "960000.00")
    assert before["total"] == "0.00"

    await _post(client, users["manager"], f"/rules/{rule['id']}/review")
    after = await _calc(client, users["viewer"], "QA")
    assert (after["total"], after["complete"]) == ("960000.00", True)
    assert after["charges"][0]["rule_id"] == rule["id"]


async def test_roles(client: AsyncClient, users: dict) -> None:
    await _post(client, users["viewer"], "/charges/", _body("QB"), 403)
    rule = await _post(client, users["editor"], "/charges/", _body("QB"), 201)
    await _post(client, users["editor"], f"/rules/{rule['id']}/review", expect=403)
    await _post(client, users["editor"], f"/rules/{rule['id']}/withdraw", {"reason": "typed twice"}, 403)
    assert (await client.get(f"{BASE}/charges/")).status_code == 401


@pytest.mark.parametrize(("role", "country"), [("manager", "QG"), ("admin", "QH")])
async def test_nobody_reviews_their_own_entry(client: AsyncClient, users: dict, role: str, country: str) -> None:
    rule = await _post(client, users[role], "/charges/", _body(country), 201)
    assert rule["entered_by"] == users[role]["id"]
    refused = await _post(client, users[role], f"/rules/{rule['id']}/review", expect=409)
    assert "second account" in refused["detail"]
    german = await client.post(
        f"{BASE}/rules/{rule['id']}/review", headers={**users[role]["headers"], "Accept-Language": "de"}
    )
    assert german.status_code == 409
    assert german.json()["detail"] != refused["detail"]
    other = users["admin" if role == "manager" else "manager"]
    assert (await _post(client, other, f"/rules/{rule['id']}/review"))["reviewed_by"] == other["id"]


async def test_states_follow_the_date_of_the_user_and_bases_every_version(client: AsyncClient, users: dict) -> None:
    editor, manager = users["editor"], users["manager"]
    v1 = await _post(client, editor, "/charges/", _body("QI", valid_until="2026-06-30"), 201)
    await _post(client, manager, f"/rules/{v1['id']}/review")

    async def state(today: str) -> str:
        res = await client.get(f"{BASE}/charges/?country=QI&search=&today={today}", headers=editor["headers"])
        return res.json()["items"][0]["current"]["state"]

    assert [await state("2026-06-30"), await state("2026-07-01")] == ["in_force", "expired"]
    await _post(client, editor, f"/rules/{v1['id']}/versions", _content(base="contract_value"), 201)
    names = (await client.get(f"{BASE}/charge-names?country=QI", headers=editor["headers"])).json()
    assert names["bases"] == ["construction_cost", "contract_value"]


async def test_the_calculation_works_on_the_read_only_demo(
    client: AsyncClient, users: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core import demo_read_only

    monkeypatch.setattr(demo_read_only, "demo_read_only_enabled", lambda: True)
    assert (await _calc(client, users["viewer"], "QJ"))["charges"] == []
    await _post(client, users["editor"], "/charges/", _body("QJ"), 403)


async def test_a_change_is_a_new_version_and_a_saved_result_keeps_the_old_one(client: AsyncClient, users: dict) -> None:
    from app.database import async_session_factory
    from app.modules.projects.models import Project

    editor, manager = users["editor"], users["manager"]
    pid = uuid.uuid4()
    async with async_session_factory() as s:
        s.add(Project(id=pid, name="LC", owner_id=uuid.UUID(editor["id"]), currency="EUR"))
        await s.commit()
    v1 = await _post(client, editor, "/charges/", _body("QC"), 201)
    await _post(client, manager, f"/rules/{v1['id']}/review")
    request = {
        "project_id": str(pid),
        "country": "QC",
        "region": "North",
        "municipality": "Exampleton",
        "on": ON,
        "currency": "EUR",
        "bases": {"construction_cost": "18000000"},
    }
    saved = await _post(client, editor, "/calculations/", request, 201)
    assert Decimal(saved["total"]) == Decimal(960000)

    v2 = await _post(client, editor, f"/rules/{v1['id']}/versions", _content(method="whole_base"), 201)
    assert (v2["version"], v2["supersedes_id"], v2["country"]) == (2, v1["id"], "QC")
    # Someone who still has version 1 open cannot overwrite version 2.
    await _post(client, editor, f"/rules/{v1['id']}/versions", _content(), 409)
    # Until the review the reviewed version stays in the total.
    assert (await _calc(client, editor, "QC"))["total"] == "960000.00"
    await _post(client, manager, f"/rules/{v2['id']}/review")
    assert (await _calc(client, editor, "QC"))["total"] == "1260000.00"

    listed = (await client.get(f"{BASE}/calculations/?project_id={pid}", headers=editor["headers"])).json()
    assert listed["total"] == 1
    row = listed["items"][0]
    assert Decimal(row["total"]) == Decimal(960000)
    assert (row["charges"][0]["rule_id"], row["charges"][0]["version"], row["outdated"]) == (v1["id"], 1, True)

    charge = (await client.get(f"{BASE}/charges/?country=QC", headers=editor["headers"])).json()["items"][0]
    assert charge["current"]["id"] == v2["id"]
    assert [(v["version"], v["state"]) for v in charge["versions"]] == [(2, "in_force"), (1, "replaced")]
    assert charge["current"]["entered_by_name"] == "Test editor"

    # Another user has no access to the project, so neither to its calculations.
    other = await client.get(f"{BASE}/calculations/?project_id={pid}", headers=users["viewer"]["headers"])
    assert other.status_code in (403, 404)
    gone = await client.delete(f"{BASE}/calculations/{row['id']}", headers=editor["headers"])
    assert gone.status_code == 204


async def test_an_unreviewed_duplicate_leaves_the_amount_but_cannot_be_reviewed(
    client: AsyncClient, users: dict
) -> None:
    editor, manager = users["editor"], users["manager"]
    first = await _post(client, editor, "/charges/", _body("QD"), 201)
    await _post(client, manager, f"/rules/{first['id']}/review")
    second = await _post(client, editor, "/charges/", _body("QD", valid_from="2026-03-01"), 201)
    out = await _calc(client, editor, "QD")
    line = out["charges"][0]
    assert (line["status"], line["rule_id"], out["total"]) == ("reviewed", first["id"], "960000.00")
    assert [d["rule_id"] for d in line["duplicates"]] == [second["id"]]
    await _post(client, manager, f"/rules/{second['id']}/review", expect=409)
    await _post(client, manager, f"/rules/{second['id']}/withdraw", {"reason": "entered twice"})
    assert (await _calc(client, editor, "QD"))["charges"][0]["duplicates"] == []


async def test_an_incomplete_rule_can_be_kept_but_not_reviewed(client: AsyncClient, users: dict) -> None:
    body = _body("QE", method=None, brackets=[], source_title="")
    rule = await _post(client, users["editor"], "/charges/", body, 201)
    listed = (await client.get(f"{BASE}/charges/?country=QE", headers=users["editor"]["headers"])).json()
    assert {"local_charges.source_required", "local_charges.method_required", "local_charges.not_reviewed"} == set(
        listed["items"][0]["current"]["issues"]
    )
    await _post(client, users["manager"], f"/rules/{rule['id']}/review", expect=409)


@pytest.mark.parametrize(
    "over",
    [
        {"valid_until": "2025-12-31"},
        {"method": "fixed", "brackets": [], "fixed_amount": "10", "minimum": "5"},
        {"rate_pct": "5"},
        {"source_url": "javascript:alert(1)"},
        {"minimum": "10", "maximum": "5"},
        {"charge_name": "--"},
        {"country": "Q"},
    ],
)
async def test_contradictory_input_is_refused(client: AsyncClient, users: dict, over: dict) -> None:
    await _post(client, users["editor"], "/charges/", _body("QF", **over), 422)


async def test_the_country_pack_names_its_charges_and_reads_this_table(client: AsyncClient, users: dict) -> None:
    editor, manager = users["editor"], users["manager"]
    names = (await client.get(f"{BASE}/charge-names?country=PR", headers=editor["headers"])).json()["names"]
    assert [n["code"] for n in names[:3]] == ["arbitrio_construccion", "patente_municipal", "ivu_municipal"]
    body = _body("PR", region="", charge_name=names[0]["name"], charge_code=names[0]["code"], currency="USD")
    rule = await _post(client, editor, "/charges/", body, 201)
    await _post(client, manager, f"/rules/{rule['id']}/review")
    out = await _calc(client, editor, "PR", region="", currency="USD")
    assert [c["status"] for c in out["charges"]] == ["reviewed", "missing", "missing"]

    from app.database import async_session_factory
    from app.modules.local_charges.service import LocalChargeService
    from app.modules.us_pr_pack import municipal

    async with async_session_factory() as s:
        rules = await LocalChargeService(s).charge_rules(municipal.COUNTRY)
    from datetime import date

    pack = municipal.calculate_all(
        "exampleton", {"construction_cost": Decimal(18000000)}, date(2026, 6, 1), rules=rules
    )
    assert pack["total_verified"] == "960000.00"

    async def charges(user: dict, expect: int = 200, **over: object) -> dict:
        request = {"municipality": "exampleton", "on": ON, **over}
        res = await client.post("/api/v1/us-pr-pack/municipal-charges/", json=request, headers=user["headers"])
        assert res.status_code == expect, res.text
        return res.json()

    # An amount nobody gave is open, not a verified zero.
    first = (await charges(users["viewer"]))["charges"][0]
    assert (first["status"], first["amount"]) == ("base_missing", None)
    assert (await charges(users["viewer"], construction_cost="0"))["charges"][0]["amount"] == "0.00"

    override = {names[0]["code"]: {"rate_pct": "1", "reviewed_by": "someone else", "source_ordinance": "Test 2"}}
    request = {"construction_cost": "1000", "overrides": override}
    await charges(editor, 403, **request)
    line = (await charges(manager, **request))["charges"][0]
    assert (line["status"], line["amount"], line["reviewed_by"]) == ("override", "10.00", manager["id"])
