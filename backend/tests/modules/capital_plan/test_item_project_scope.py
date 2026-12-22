"""Items linked to a project the caller cannot open stay out of every read and every change."""

from __future__ import annotations

import io
import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from openpyxl import load_workbook

from app.modules.capital_plan import service as service_mod
from app.modules.capital_plan.models import CapitalPlan, CapitalPlanItem, CapitalPlanScenario
from app.modules.capital_plan.schemas import ApplyStatuses, ItemPatch
from app.modules.capital_plan.service import CapitalPlanService
from tests._pg import transactional_session

MINE, FOREIGN = uuid.uuid4(), uuid.uuid4()
USER = str(uuid.uuid4())


@pytest_asyncio.fixture
async def world(monkeypatch: pytest.MonkeyPatch):
    async def _reach(_session, user_id, *, live_only: bool = False):
        return {MINE} if user_id == USER else None

    monkeypatch.setattr(service_mod, "accessible_project_ids", _reach)
    async with transactional_session() as s:
        plan = CapitalPlan(name="P", currency="EUR", start_year=2027, horizon_years=3)
        s.add(plan)
        await s.flush()
        scen = CapitalPlanScenario(plan_id=plan.id, name="Base", is_baseline=True)
        s.add(scen)
        await s.flush()
        rows = {}
        for key, pid in (("mine", MINE), ("foreign", FOREIGN), ("open", None)):
            item = CapitalPlanItem(
                scenario_id=scen.id,
                project_id=pid,
                title=f"item-{key}",
                start_year=2027,
                total_cost=Decimal("100"),
                phasing_json=[],
            )
            s.add(item)
            rows[key] = item
        await s.flush()
        yield s, plan, scen, rows


@pytest.mark.asyncio
async def test_list_and_count_leave_out_foreign_items(world) -> None:
    s, _plan, scen, rows = world
    items, total = await CapitalPlanService(s).list_items(scen.id, user_id=USER)
    assert {i.title for i in items} == {"item-mine", "item-open"}
    assert total == 2
    # An unrestricted caller (admin) still sees all three.
    _, all_total = await CapitalPlanService(s).list_items(scen.id, user_id="admin")
    assert all_total == 3


@pytest.mark.asyncio
async def test_foreign_item_cannot_be_changed_or_deleted(world) -> None:
    s, _plan, scen, rows = world
    svc = CapitalPlanService(s)
    foreign = rows["foreign"]
    with pytest.raises(HTTPException) as err:
        await svc.patch_item(foreign.id, ItemPatch(title="x"), USER)
    assert err.value.status_code == 404
    with pytest.raises(HTTPException) as err:
        await svc.delete_item(foreign.id, USER)
    assert err.value.status_code == 404
    with pytest.raises(HTTPException) as err:
        await svc.apply_statuses(scen.id, ApplyStatuses(items=[{"id": foreign.id, "status": "funded"}]), USER)
    assert err.value.status_code == 404
    assert foreign.title == "item-foreign" and foreign.status == "proposed"


@pytest.mark.asyncio
async def test_summary_compare_and_export_leave_out_foreign_items(world) -> None:
    s, plan, scen, rows = world
    svc = CapitalPlanService(s)
    summary = await svc.summary(scen.id, USER)
    assert str(rows["foreign"].id) not in {r["id"] for r in summary["items"]}
    assert str(rows["foreign"].id) not in summary["unfunded"]
    suggestion = await svc.autofund(scen.id, USER)
    assert str(rows["foreign"].id) not in str(suggestion["items"])
    compared = await svc.compare(plan.id, scen.id, scen.id, USER)
    assert str(rows["foreign"].id) not in str(compared)
    book = load_workbook(io.BytesIO(await svc.export_xlsx(scen.id, "en", USER)))
    titles = {row[0] for row in book.active.iter_rows(values_only=True)}
    assert "item-foreign" not in titles and "item-mine" in titles
