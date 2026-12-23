"""A manager who cannot open every project still gets the plan's real numbers, and cannot delete what is not shown."""

from __future__ import annotations

import io
from collections.abc import AsyncIterator
from decimal import Decimal
from types import SimpleNamespace

import pytest
import pytest_asyncio
from openpyxl import load_workbook

from app.modules.capital_plan.models import CapitalPlan, CapitalPlanEnvelope, CapitalPlanItem, CapitalPlanScenario
from app.modules.capital_plan.permissions import register_capital_plan_permissions
from app.modules.capital_plan.router import router
from app.modules.capital_plan.validators import register_capital_plan_rules
from tests._pg import transactional_session
from tests.modules._lane_http import PACKS, http, make_app, make_project, make_user

pytestmark = pytest.mark.asyncio

C = "/v1/capital_plan"
SECRET = "Harbour tunnel"


@pytest_asyncio.fixture
async def world() -> AsyncIterator[SimpleNamespace]:
    register_capital_plan_permissions()
    register_capital_plan_rules()
    async with transactional_session() as s:
        owner, partial = await make_user(s, "manager"), await make_user(s, "manager")
        admin = await make_user(s, "admin")
        hidden = await make_project(s, owner, PACKS[0])
        mine = await make_project(s, partial, PACKS[0])
        plan = CapitalPlan(name="P", currency="EUR", start_year=2027, horizon_years=2)
        s.add(plan)
        await s.flush()
        s.add(CapitalPlanEnvelope(plan_id=plan.id, year=2027, amount=Decimal("250"), label=""))
        base = CapitalPlanScenario(plan_id=plan.id, name="Base", is_baseline=True)
        what_if = CapitalPlanScenario(plan_id=plan.id, name="What if", is_baseline=False)
        s.add_all([base, what_if])
        await s.flush()

        def item(scenario, project, title, cost, status="proposed", priority=3):
            return CapitalPlanItem(
                scenario_id=scenario.id,
                project_id=project.id if project else None,
                title=title,
                priority=priority,
                start_year=2027,
                total_cost=Decimal(cost),
                phasing_json=[],
                status=status,
            )

        s.add_all(
            [
                item(base, hidden, SECRET, "100", "funded", 5),
                item(base, hidden, f"{SECRET} 2", "0", "deferred"),
                item(base, mine, "School", "100"),
                item(base, None, "Bridge", "100"),
                item(what_if, hidden, f"{SECRET} 3", "40"),
            ]
        )
        await s.flush()
        yield SimpleNamespace(s=s, plan=plan, base=base, what_if=what_if, partial=partial, owner=owner, admin=admin)


def _as(w, user, role="manager"):
    return http(make_app(router, C, w.s, user.id, role=role))


async def test_summary_export_and_compare_count_what_is_not_shown(world) -> None:
    w = world
    rows, demand_rows = {}, {}
    for who, user in (("partial", w.partial), ("admin", w.admin)):
        async with _as(w, user) as c:
            summary = (await c.get(f"{C}/scenarios/{w.base.id}/summary/")).json()
            rows[who] = summary["rows"][0]
            book = await c.get(f"{C}/scenarios/{w.base.id}/export/")
            compared = await c.get(f"{C}/plans/{w.plan.id}/compare/", params={"a": w.base.id, "b": w.what_if.id})
        sheet = list(load_workbook(io.BytesIO(book.content)).active.iter_rows(values_only=True))
        demand_rows[who] = next(r for r in sheet if r[0] == "Demand")
        assert compared.json()["years"][0]["demand_a"] == "300.00"
        assert compared.json()["years"][0]["demand_b"] == "40.00"
        shown = f"{summary}{sheet}{compared.json()}"
        assert (SECRET in shown) is (who == "admin")
        assert "cp.year_over_envelope" in {f["rule_id"] for f in summary["findings"]}
    assert (rows["partial"]["demand"], rows["partial"]["gap"]) == ("300.00", "-50.00")
    assert rows["partial"]["restricted_demand"] == "100.00"
    assert rows["admin"] == {**rows["partial"], "restricted_demand": "0.00"}
    assert demand_rows["partial"] == demand_rows["admin"]


async def test_the_funding_suggestion_leaves_committed_money_alone(world) -> None:
    w = world
    async with _as(w, w.partial) as c:
        got = (await c.post(f"{C}/scenarios/{w.base.id}/autofund/")).json()
    assert len(got["items"]) == 2 and SECRET not in str(got)
    # 250 less the 100 already funded elsewhere pays for one of the two.
    assert sorted(i["status"] for i in got["items"]) == ["funded", "proposed"]
    async with _as(w, w.admin) as c:
        assert len((await c.post(f"{C}/scenarios/{w.base.id}/autofund/")).json()["items"]) == 3


async def test_deleting_needs_access_to_every_item_that_would_go(world) -> None:
    w = world
    async with _as(w, w.partial) as c:
        assert (await c.delete(f"{C}/plans/{w.plan.id}/scenarios/{w.what_if.id}/")).status_code == 403
        assert (await c.delete(f"{C}/plans/{w.plan.id}/")).status_code == 403
        # A copy they made themselves holds nothing the source does not, so it can go.
        copy = (await c.post(f"{C}/plans/{w.plan.id}/scenarios/{w.base.id}/clone/")).json()["id"]
        assert (await c.delete(f"{C}/plans/{w.plan.id}/scenarios/{copy}/")).status_code == 204
        own = (await c.post(f"{C}/plans/", json={"name": "Own", "currency": "EUR", "start_year": 2027})).json()["id"]
        assert (await c.delete(f"{C}/plans/{own}/")).status_code == 204
    async with _as(w, w.owner) as c:
        assert (await c.delete(f"{C}/plans/{w.plan.id}/scenarios/{w.what_if.id}/")).status_code == 204
    async with _as(w, w.admin) as c:
        assert (await c.delete(f"{C}/plans/{w.plan.id}/")).status_code == 204
