"""QMS API: every id-bearing endpoint answers 404 to a foreign project, cross-record links
stay inside the project, and calibrations keep their tenant-wide gate on every verb."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.projects.models import Project
from app.modules.qms.permissions import register_qms_permissions
from app.modules.qms.router import router as qms_router
from app.modules.users.models import User
from tests._pg import transactional_session

pytestmark = pytest.mark.tenant_isolation


@pytest_asyncio.fixture
async def session() -> AsyncIterator:
    async with transactional_session() as s:
        yield s


async def _user(session) -> uuid.UUID:
    u = User(email=f"q{uuid.uuid4().hex[:8]}@example.com", hashed_password="x")
    session.add(u)
    await session.flush()
    return u.id


async def _project(session, owner: uuid.UUID, country: str = "DE") -> uuid.UUID:
    p = Project(name="P", owner_id=owner, country_code=country)
    session.add(p)
    await session.flush()
    return p.id


def _app(session, caller: uuid.UUID, role: str = "admin", permissions: list[str] | None = None) -> FastAPI:
    register_qms_permissions()
    app = FastAPI()
    app.include_router(qms_router, prefix="/q")

    async def _s() -> AsyncIterator:
        yield session

    async def _uid() -> str:
        return str(caller)

    async def _payload() -> dict[str, Any]:
        return {"sub": str(caller), "role": role, "permissions": permissions or []}

    app.dependency_overrides[get_session] = _s
    app.dependency_overrides[get_current_user_id] = _uid
    app.dependency_overrides[get_current_user_payload] = _payload
    return app


@asynccontextmanager
async def _http(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c


async def _ok(r, code: int = 201) -> dict[str, Any]:
    assert r.status_code == code, r.text
    return r.json() if r.content else {}


async def _seed_project(c: AsyncClient, project: uuid.UUID, currency: str) -> dict[str, str]:
    """One of every QMS record in ``project``; ``currency`` is the pack's money."""
    pid = str(project)
    plan = await _ok(await c.post("/q/itp-plans", json={"project_id": pid, "name": "Slab", "work_type": "concrete"}))
    item = await _ok(
        await c.post(
            f"/q/itp-plans/{plan['id']}/items",
            json={"control_point_name": "Rebar", "hold_witness_point": "hold"},
        )
    )
    insp = await _ok(await c.post("/q/inspections", json={"project_id": pid, "itp_item_id": item["id"]}))
    ncr = await _ok(
        await c.post(
            "/q/ncrs",
            json={
                "project_id": pid,
                "title": "Honeycombing",
                "description": "d",
                "severity": "major",
                "cost_impact_currency": currency,
                "cost_impact_amount": "1500",
            },
        )
    )
    action = await _ok(await c.post(f"/q/ncrs/{ncr['id']}/actions", json={"description": "Repair"}))
    punch = await _ok(await c.post("/q/punch-items", json={"project_id": pid, "title": "Paint"}))
    audit = await _ok(await c.post("/q/audits", json={"project_id": pid, "audit_type": "supplier"}))
    return {
        "plan": plan["id"],
        "item": item["id"],
        "insp": insp["id"],
        "ncr": ncr["id"],
        "action": action["id"],
        "punch": punch["id"],
        "audit": audit["id"],
    }


# Two country packs: the German project books in EUR, the Japanese one in 0-decimal JPY.
PACKS = [("DE", "EUR"), ("JP", "JPY")]


@pytest.mark.asyncio
@pytest.mark.parametrize(("country", "currency"), PACKS)
async def test_foreign_project_gets_404_on_every_id_endpoint(session, country, currency) -> None:
    victim = await _user(session)
    attacker = await _user(session)
    vproject = await _project(session, victim, country)
    aproject = await _project(session, attacker, country)
    async with _http(_app(session, victim)) as c:
        ids = await _seed_project(c, vproject, currency)
    one = uuid.uuid4()
    i = ids
    calls = [
        ("get", f"/q/itp-plans?project_id={vproject}", None),
        ("post", "/q/itp-plans", {"project_id": str(vproject), "name": "x", "work_type": "w"}),
        ("get", f"/q/itp-plans/{i['plan']}/items", None),
        ("post", f"/q/itp-plans/{i['plan']}/items", {"control_point_name": "x"}),
        ("patch", f"/q/itp-plans/{i['plan']}/items/{i['item']}/link-spec", {"csi_section_ref": "03"}),
        ("post", f"/q/itp-plans/{i['plan']}/activate", None),
        ("get", f"/q/itp-plans/{i['plan']}/items/{i['item']}/gate-status", None),
        ("get", f"/q/itp-plans/{i['plan']}/compliance-export", None),
        ("get", f"/q/inspections?project_id={vproject}", None),
        ("post", "/q/inspections", {"project_id": str(vproject)}),
        ("get", f"/q/inspections/{i['insp']}", None),
        ("patch", f"/q/inspections/{i['insp']}", {"notes": "x"}),
        ("post", f"/q/inspections/{i['insp']}/complete?result=passed", None),
        ("post", f"/q/inspections/{i['insp']}/sign", {"signer_role": "GC"}),
        ("get", f"/q/inspections/{i['insp']}/signatures", None),
        ("get", f"/q/inspections/{i['insp']}/evidence", None),
        ("post", f"/q/inspections/{i['insp']}/attach-evidence", {"document_id": str(one)}),
        ("get", f"/q/inspections/{i['insp']}/hold-point-status", None),
        ("post", f"/q/inspections/{i['insp']}/release", {"justification": "x"}),
        ("get", f"/q/inspections/{i['insp']}/release", None),
        ("get", f"/q/inspections/{i['insp']}/compliance-export", None),
        ("get", f"/q/ncrs?project_id={vproject}", None),
        ("post", "/q/ncrs", {"project_id": str(vproject), "title": "x", "description": "d", "severity": "minor"}),
        ("get", f"/q/ncrs/{i['ncr']}", None),
        ("patch", f"/q/ncrs/{i['ncr']}", {"title": "x"}),
        ("post", f"/q/ncrs/{i['ncr']}/actions", {"description": "x"}),
        ("get", f"/q/ncrs/{i['ncr']}/actions", None),
        ("post", f"/q/ncrs/{i['ncr']}/actions/{i['action']}/verify", None),
        ("post", f"/q/ncrs/{i['ncr']}/escalate-to-variation?variation_id={one}", None),
        ("post", f"/q/ncrs/{i['ncr']}/close", None),
        ("get", f"/q/punch-items?project_id={vproject}", None),
        ("post", "/q/punch-items", {"project_id": str(vproject), "title": "x"}),
        ("patch", f"/q/punch-items/{i['punch']}", {"title": "x"}),
        ("patch", f"/q/punch-items/{i['punch']}/assign?assigned_to={one}", None),
        ("post", f"/q/punch-items/{i['punch']}/close", None),
        ("get", f"/q/audits?project_id={vproject}", None),
        ("post", "/q/audits", {"project_id": str(vproject), "audit_type": "internal"}),
        ("patch", f"/q/audits/{i['audit']}", {"audit_scope": "x"}),
        ("post", f"/q/audits/{i['audit']}/findings", {"finding_type": "minor", "description": "x"}),
        ("post", f"/q/audits/{i['audit']}/complete", None),
        ("post", f"/q/audits/{i['audit']}/link-subcontractor?subcontractor_id={one}", None),
        ("get", f"/q/reports/copq?project_id={vproject}", None),
        ("get", f"/q/reports/first-pass-yield?project_id={vproject}", None),
        ("get", f"/q/reports/fpy-trend?project_id={vproject}", None),
        ("get", f"/q/reports/copq-detailed?project_id={vproject}", None),
        (
            "post",
            "/q/reports/management-review",
            {"project_id": str(vproject), "period_from": "2026-01-01", "period_to": "2026-06-30"},
        ),
        ("get", f"/q/calibrations?project_id={vproject}", None),
        ("get", f"/q/calibrations/expiring?project_id={vproject}", None),
        ("post", f"/q/itp-templates/{one}/clone", {"project_id": str(vproject)}),
        # cross-record references: the attacker's own project, the victim's records
        ("post", "/q/inspections", {"project_id": str(aproject), "itp_item_id": i["item"]}),
        (
            "post",
            "/q/ncrs",
            {
                "project_id": str(aproject),
                "title": "x",
                "description": "d",
                "severity": "minor",
                "linked_inspection_id": i["insp"],
            },
        ),
    ]
    async with _http(_app(session, attacker)) as c:
        wrong = []
        for method, url, body in calls:
            r = await (c.request(method, url, json=body) if body is not None else c.request(method, url))
            if r.status_code != 404:
                wrong.append((method, url.replace(str(vproject), "P"), r.status_code, r.text[:80]))
        assert not wrong, wrong

    # Nothing of the victim changed.
    async with _http(_app(session, victim)) as c:
        assert (await c.get(f"/q/ncrs/{i['ncr']}")).json()["title"] == "Honeycombing"
        assert (await c.get(f"/q/ncrs/{i['ncr']}")).json()["cost_impact_currency"] == currency
        assert (await c.get(f"/q/inspections?project_id={aproject}")).status_code == 404


@pytest.mark.asyncio
async def test_ncr_patch_cannot_link_foreign_inspection_or_variation(session) -> None:
    a, b = await _user(session), await _user(session)
    pa, pb = await _project(session, a), await _project(session, b)
    async with _http(_app(session, a)) as ca:
        ia = await _seed_project(ca, pa, "EUR")
    async with _http(_app(session, b)) as cb:
        ib = await _seed_project(cb, pb, "USD")
        r = await cb.patch(f"/q/ncrs/{ib['ncr']}", json={"linked_inspection_id": ia["insp"]})
        assert r.status_code == 404
        r = await cb.patch(f"/q/ncrs/{ib['ncr']}", json={"linked_variation_id": str(uuid.uuid4())})
        assert r.status_code == 404
        r = await cb.patch(f"/q/ncrs/{ib['ncr']}", json={"linked_inspection_id": ib["insp"]})
        assert r.status_code == 200 and r.json()["linked_inspection_id"] == ib["insp"]


@pytest.mark.asyncio
async def test_calibration_dates_and_tenant_wide_gate(session) -> None:
    admin = await _user(session)
    editor = await _user(session)
    project = await _project(session, admin)
    today = date(2026, 3, 1)
    base = {
        "instrument_id": "TW-1",
        "instrument_name": "Torque wrench",
        "instrument_type": "torque",
        "calibration_date": today.isoformat(),
        "valid_until": (today + timedelta(days=200)).isoformat(),
    }
    async with _http(_app(session, admin)) as c:
        tenant = await _ok(await c.post("/q/calibrations", json=base))
        scoped = await _ok(await c.post("/q/calibrations", json={**base, "project_id": str(project)}))
        # valid_until must stay after calibration_date on update too
        r = await c.patch(
            f"/q/calibrations/{scoped['id']}", json={"valid_until": (today - timedelta(days=1)).isoformat()}
        )
        assert r.status_code == 400
        r = await c.patch(
            f"/q/calibrations/{scoped['id']}", json={"calibration_date": (today + timedelta(days=300)).isoformat()}
        )
        assert r.status_code == 400
        r = await c.patch(f"/q/calibrations/{scoped['id']}", json={"notes": "ok"})
        assert r.status_code == 200

    perms = ["qms.calibration.read", "qms.calibration.write", "qms.calibration.delete"]
    async with _http(_app(session, editor, role="editor", permissions=perms)) as c:
        assert (await c.patch(f"/q/calibrations/{tenant['id']}", json={"notes": "hax"})).status_code == 403
        assert (await c.delete(f"/q/calibrations/{tenant['id']}")).status_code == 403
        assert (await c.post("/q/calibrations", json=base)).status_code == 403
    async with _http(_app(session, editor, role="manager", permissions=[*perms, "qms.calibration.tenant_write"])) as c:
        assert (await c.patch(f"/q/calibrations/{tenant['id']}", json={"notes": "fine"})).status_code == 200
        assert (await c.delete(f"/q/calibrations/{tenant['id']}")).status_code == 204


@pytest.mark.asyncio
@pytest.mark.parametrize(("country", "currency"), PACKS)
async def test_ncr_money_needs_currency_and_templates_roundtrip(session, country, currency) -> None:
    owner = await _user(session)
    project = await _project(session, owner, country)
    async with _http(_app(session, owner)) as c:
        body = {
            "project_id": str(project),
            "title": "t",
            "description": "d",
            "severity": "minor",
            "cost_impact_amount": "10",
        }
        assert (await c.post("/q/ncrs", json=body)).status_code == 400  # amount without currency
        ncr = await _ok(await c.post("/q/ncrs", json={**body, "cost_impact_currency": currency}))
        assert ncr["cost_impact_currency"] == currency
        copq = (await c.get(f"/q/reports/copq?project_id={project}&currency={currency}")).json()
        assert copq["currency"] == currency
        assert Decimal(copq["ncr_cost_total"]) == Decimal("10")  # the pack's money is neither converted nor rounded

        tpl = await _ok(
            await c.post(
                "/q/itp-templates",
                json={
                    "csi_division": "03",
                    "work_type": "concrete",
                    "name": f"Slab {country}",
                    "items": [{"control_point_name": "Rebar", "hold_witness_point": "hold"}],
                },
            )
        )
        assert [t["id"] for t in (await _ok(await c.get("/q/itp-templates?csi_division=03"), 200))] == [tpl["id"]]
        assert (await c.patch(f"/q/itp-templates/{tpl['id']}", json={"name": "Renamed"})).json()["name"] == "Renamed"
        plan = await _ok(await c.post(f"/q/itp-templates/{tpl['id']}/clone", json={"project_id": str(project)}))
        assert plan["project_id"] == str(project)
        assert (await c.get(f"/q/itp-plans/{plan['id']}/items")).json()["total"] == 1
        assert (await c.patch(f"/q/itp-templates/{uuid.uuid4()}", json={"name": "x"})).status_code == 404
        assert (await c.delete(f"/q/itp-templates/{tpl['id']}")).status_code == 204
        assert (await c.delete(f"/q/itp-templates/{tpl['id']}")).status_code == 404


@pytest.mark.asyncio
async def test_boq_position_and_document_of_another_project_cannot_be_linked(session) -> None:
    from app.modules.boq.models import BOQ, Position
    from app.modules.documents.models import Document

    a, b = await _user(session), await _user(session)
    pa, pb = await _project(session, a), await _project(session, b)
    boq = BOQ(project_id=pa, name="B")
    session.add(boq)
    await session.flush()
    position = Position(boq_id=boq.id, ordinal="1", description="d", unit="m3")
    document = Document(project_id=pa, name="photo.jpg")
    session.add_all([position, document])
    await session.flush()

    async with _http(_app(session, b)) as c:
        ids = await _seed_project(c, pb, "USD")
        plan, item, insp = ids["plan"], ids["item"], ids["insp"]
        r = await c.post(
            f"/q/itp-plans/{plan}/items",
            json={"control_point_name": "x", "boq_position_id": str(position.id)},
        )
        assert r.status_code == 404
        r = await c.patch(
            f"/q/itp-plans/{plan}/items/{item}/link-spec",
            json={"boq_position_id": str(position.id)},
        )
        assert r.status_code == 404
        r = await c.post(f"/q/inspections/{insp}/attach-evidence", json={"document_id": str(document.id)})
        assert r.status_code == 404
    async with _http(_app(session, a)) as c:
        ids = await _seed_project(c, pa, "EUR")
        r = await c.patch(
            f"/q/itp-plans/{ids['plan']}/items/{ids['item']}/link-spec",
            json={"boq_position_id": str(position.id)},
        )
        assert r.status_code == 200, r.text
        r = await c.post(f"/q/inspections/{ids['insp']}/attach-evidence", json={"document_id": str(document.id)})
        assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_copq_never_adds_one_currency_to_another(session) -> None:
    owner = await _user(session)
    project = Project(name="P", owner_id=owner, country_code="DE", currency="EUR")
    session.add(project)
    await session.flush()

    def ncr(currency: str, amount: str) -> dict[str, str]:
        return {
            "project_id": str(project.id),
            "title": "t",
            "description": "d",
            "severity": "minor",
            "cost_impact_currency": currency,
            "cost_impact_amount": amount,
        }

    async with _http(_app(session, owner)) as c:
        await _ok(await c.post("/q/ncrs", json=ncr("EUR", "100")))
        await _ok(await c.post("/q/ncrs", json=ncr("JPY", "30000")))
        r = (await c.get(f"/q/reports/copq?project_id={project.id}")).json()
        assert {k: Decimal(v) for k, v in r["ncr_by_currency"].items()} == {"EUR": 100, "JPY": 30000}
        assert Decimal(r["ncr_cost_total"]) == 100  # no JPY rate: left out, not added as euros
        assert r["ncr_unconverted_currencies"] == ["JPY"] and r["ncr_currency_mixed"] is True
        detailed = (await c.get(f"/q/reports/copq-detailed?project_id={project.id}")).json()
        assert detailed["ncr_unconverted_currencies"] == ["JPY"]

        project.fx_rates = [{"code": "JPY", "rate": "0.006"}]
        await session.flush()
        r = (await c.get(f"/q/reports/copq?project_id={project.id}")).json()
        assert Decimal(r["ncr_cost_total"]) == Decimal("280")  # 100 + 30000 * 0.006
        assert r["ncr_unconverted_currencies"] == [] and r["ncr_currency_mixed"] is False
