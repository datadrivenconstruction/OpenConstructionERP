# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Branch report: branch own scope 1/2 energy + construction projects (parent link), group = sum of branches."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio

from app.modules.carbon.lifecycle_service import CarbonLifecycleService
from app.modules.carbon.models import CarbonInventory, EmbodiedCarbonEntry
from tests._pg import transactional_session

D = Decimal
YEAR = 2032


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        yield s


async def _project(session, owner, name, parent=None):
    from app.modules.projects.models import Project

    p = Project(id=uuid.uuid4(), name=name, owner_id=owner, parent_project_id=parent)
    session.add(p)
    await session.flush()
    return p.id


async def _embodied(session, project_id, kg, stage="a1a3", year=YEAR):
    inv = CarbonInventory(project_id=project_id, name="Inv", as_of_date=date(year, 6, 30))
    session.add(inv)
    await session.flush()
    session.add(EmbodiedCarbonEntry(inventory_id=inv.id, quantity=1, unit="kg", carbon_kg=D(kg), stage=stage))
    await session.flush()
    return inv.id


async def _confirmed(svc, project_id, carrier, amount, unit):
    row = await svc.suggest_from_invoice(
        {"project_id": project_id, "carrier": carrier, "amount": D(amount), "unit": unit, "period": f"{YEAR}-03"}, None
    )
    return await svc.confirm_activity(row.id, {}, None, True)


@pytest.mark.asyncio
async def test_group_total_is_sum_of_branches_without_double_counting(session) -> None:
    from app.modules.users.models import User

    user = User(
        id=uuid.uuid4(), email=f"u-{uuid.uuid4().hex[:8]}@t.local", hashed_password="x", full_name="T", role="admin"
    )
    session.add(user)
    await session.flush()
    svc = CarbonLifecycleService(session)
    a = await _project(session, user.id, "Branch A")
    b = await _project(session, user.id, "Branch B")
    a1 = await _project(session, user.id, "A project 1", a)
    a2 = await _project(session, user.id, "A project 2", a)
    b1 = await _project(session, user.id, "B project 1", b)
    inv = await _embodied(session, a1, "1000")
    await _embodied(session, a2, "500", stage="a5")
    await _embodied(session, a2, "7", year=YEAR - 1)  # other year, ignored
    await _embodied(session, b1, "250")
    own_a = await _confirmed(svc, a, "electricity", "10000", "kWh")  # 3800 kg scope 2
    await _confirmed(svc, a, "diesel", "100", "L")  # 266 kg scope 1
    await _confirmed(svc, b, "natural_gas", "1000", "kWh")  # 201 kg
    proj_act = await _confirmed(svc, b1, "diesel", "50", "L")  # 133 kg booked on the project
    await svc.suggest_from_invoice(
        {"project_id": a, "carrier": "diesel", "amount": D("9"), "unit": "L", "period": f"{YEAR}-04"}, None
    )

    rep = await svc.branch_report(YEAR, None, True)
    by = {x["name"]: x for x in rep["branches"]}
    assert set(by) == {"Branch A", "Branch B"}
    ba = by["Branch A"]
    assert D(ba["own"]["scope2_co2e_kg"]) == D("3800") and D(ba["own"]["scope1_co2e_kg"]) == D("266")
    assert str(own_a.id) in ba["own"]["activity_ids"] and len(ba["own"]["activity_ids"]) == 2  # suggestion excluded
    pa = {p["name"]: p for p in ba["projects"]}
    assert D(pa["A project 1"]["embodied_co2e_kg"]) == D("1000") and pa["A project 1"]["inventory_id"] == str(inv)
    assert D(pa["A project 2"]["embodied_co2e_kg"]) == D("500")
    assert D(ba["co2e_kg"]) == D("3800") + D("266") + D("1500")
    bb = by["Branch B"]
    assert D(bb["own"]["co2e_kg"]) == D("201")  # project activity is not in the branch own figures
    assert bb["projects"][0]["activity_ids"] == [str(proj_act.id)]
    assert D(bb["co2e_kg"]) == D("201") + D("250") + D("133")
    assert D(rep["total"]["co2e_kg"]) == D(ba["co2e_kg"]) + D(bb["co2e_kg"])
    assert D(rep["total"]["own_co2e_kg"]) + D(rep["total"]["projects_co2e_kg"]) == D(rep["total"]["co2e_kg"])

    report = await svc.generate_company_report(
        year=YEAR,
        template="esrs_e1",
        net_revenue=D("0"),
        currency="EUR",
        company_name="X",
        project_ids=None,
        user_id=None,
        admin=True,
    )
    assert report.audit["branches"]["total"] == rep["total"]
