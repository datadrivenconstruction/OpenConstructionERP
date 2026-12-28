# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Every project total counts each piece of work once.

Worked example: a bill of 100,000 takes an approved change order of 10,000, so
it stands at 110,000 while the section row of the order stores another 10,000.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.modules.bi_dashboards.kpi_spec import _bind_boq_position
from app.modules.bi_dashboards.kpis import _boq_baseline_for_project
from app.modules.boq.models import BOQ, Position
from app.modules.boq.repository import BOQRepository
from app.modules.boq.schemas import PositionResponse
from app.modules.boq.service import BOQService, build_position_response
from app.modules.changeorders.models import ChangeOrder, ChangeOrderItem
from app.modules.changeorders.service import ChangeOrderService
from app.modules.cost_benchmarks.service import CostBenchmarksService
from app.modules.costmodel.service import CostModelService
from app.modules.dashboard.service import compute_boq_summary
from app.modules.estimate_checks.kpis import compute_kpis
from app.modules.estimate_checks.service import _position_dict
from app.modules.estimate_rollup.service import compute_estimate_rollup
from app.modules.finance.models import ProjectBudget
from app.modules.finance.service import FinanceService
from app.modules.projects.models import Project
from app.modules.projects.router import dashboard_cards, project_dashboard
from app.modules.projects.service import ProjectService
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio

D = Decimal
TOTAL = D("110000")


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _project(session: AsyncSession) -> Project:
    project = Project(name=f"Once {uuid.uuid4().hex[:6]}", currency="EUR", owner_id=uuid.uuid4())
    session.add(project)
    await session.flush()
    return project


async def _bill(session: AsyncSession, project: Project, amount: str, **over: object) -> BOQ:
    boq = BOQ(**{"project_id": project.id, "name": "Estimate", "status": "draft", "metadata_": {}, **over})
    session.add(boq)
    await session.flush()
    session.add(
        Position(
            boq_id=boq.id,
            ordinal="1",
            description="Works",
            unit="m2",
            quantity="1",
            unit_rate=amount,
            total=amount,
            wbs_id="A",
        )
    )
    await session.flush()
    return boq


async def _order(session: AsyncSession, project: Project) -> ChangeOrder:
    order = ChangeOrder(
        project_id=project.id, code="CO-1", title="Extra", description="", currency="EUR", cost_impact=D("10000")
    )
    session.add(order)
    await session.flush()
    session.add(
        ChangeOrderItem(
            change_order_id=order.id,
            description="Extra work",
            change_type="added",
            unit="m2",
            original_quantity="0",
            new_quantity="1",
            original_rate="0",
            new_rate="10000",
            cost_delta="10000",
        )
    )
    await session.flush()
    return order


async def _bill_with_order(session: AsyncSession) -> tuple[Project, BOQ, ChangeOrder]:
    """The worked example, the order written into the bill by the real writeback."""
    project = await _project(session)
    boq = await _bill(session, project, "100000")
    order = await _order(session, project)
    applied = await ChangeOrderService(session)._apply_to_boq(order, boq_id=boq.id)
    assert applied["applied"] is True
    assert D(applied["section_total"]) == D("10000")
    session.expire_all()
    for row in (project, boq, order):
        await session.refresh(row)
    return project, boq, order


async def _screens(session: AsyncSession, project: Project) -> dict[str, Decimal]:
    """The project's estimate as every screen that sums bills reports it."""
    payload = {"sub": str(project.owner_id), "role": "admin"}
    pid = project.id
    cards = await dashboard_cards(session, payload["sub"], payload)
    card = next(c if isinstance(c, dict) else c.model_dump() for c in cards if str(_get(c, "id")) == str(pid))
    detail = await project_dashboard(
        pid, session, payload["sub"], payload, service=ProjectService(session, get_settings())
    )
    summary = await compute_boq_summary(session, [project])
    variance = await CostModelService(session).get_variance(pid)
    items = await BOQService(session).get_line_items(pid)
    benchmarks = CostBenchmarksService(session, tenant_id=str(uuid.uuid4()))
    return {
        "cards": D(str(card["boq_total_value"])),
        "project dashboard": D(str(detail["budget"]["original"])),
        "portfolio dashboard": D(summary["by_project"][0]["total_value"]),
        "estimate rollup": (await compute_estimate_rollup(session, pid)).boq_base,
        "variance": D(str(variance.current)),
        "evm baseline": await _boq_baseline_for_project(session, pid, {}, "EUR"),
        "line items": sum((D(str(i["total_cost"])) for i in items), D("0")),
        "benchmark": D(str((await benchmarks.capture_project(pid)).total_cost)),
    }


def _get(obj: object, name: str) -> object:
    return obj[name] if isinstance(obj, dict) else getattr(obj, name)


async def test_a_change_order_section_is_not_added_to_its_own_lines(session: AsyncSession) -> None:
    project, _, _ = await _bill_with_order(session)
    screens = await _screens(session, project)
    assert screens == dict.fromkeys(screens, TOTAL)


async def test_a_revision_replaces_its_source_in_every_total(session: AsyncSession) -> None:
    project = await _project(session)
    r0 = await _bill(session, project, "100")
    await _bill(session, project, "110", parent_estimate_id=r0.id, metadata_={"revision": {"number": 1}})
    screens = await _screens(session, project)
    assert screens == dict.fromkeys(screens, D("110"))


async def test_independent_bills_are_still_added_together(session: AsyncSession) -> None:
    project = await _project(session)
    await _bill(session, project, "100", status="final", approved_at="2026-01-01")
    await _bill(session, project, "50")
    screens = await _screens(session, project)
    assert screens == dict.fromkeys(screens, D("150"))


async def test_the_raw_breakdown_and_the_snapshot_match_the_bill_total(session: AsyncSession) -> None:
    _, boq, _ = await _bill_with_order(session)
    session.add(
        Position(
            boq_id=boq.id,
            ordinal="2",
            description="Provisional, priced without a total",
            unit="m2",
            quantity="1",
            unit_rate="777",
            total="777",
            metadata_={"gaeb_provis": "WithoutTotal"},
        )
    )
    await session.flush()
    session.expire_all()
    await session.refresh(boq)
    service = BOQService(session)
    raw = (await BOQRepository(session).totals_for_boqs([boq.id]))[boq.id]
    listed = (await service.compute_boq_totals([boq.id]))[boq.id]
    assert raw["direct_cost"] == D(str(listed["direct_cost"])) == TOTAL
    snapshot = await service.create_snapshot(boq.id)
    assert D(snapshot.total_value) == TOTAL


async def test_locking_after_an_approved_order_budgets_the_order_once(session: AsyncSession) -> None:
    project, boq, order = await _bill_with_order(session)
    finance = FinanceService(session)

    async def revised() -> Decimal:
        rows = (await session.execute(select(ProjectBudget).where(ProjectBudget.project_id == project.id))).scalars()
        return sum((D(str(r.revised_budget)) for r in rows), D("0"))

    # A budget seeded before the order had its row holds the order's lines...
    await finance.seed_budget_from_boq(project.id, boq.id)
    assert await revised() == TOTAL
    written = await ChangeOrderService(session)._write_budget_delta_row(
        order_id=order.id, project_id_uuid=project.id, code="CO-1", cost_impact=D("10000"), currency="EUR"
    )
    assert written["action"] == "created"
    # ...and the next lock hands them over to that row.
    await finance.seed_budget_from_boq(project.id, boq.id)
    assert await revised() == TOTAL


async def test_a_bill_first_locked_after_the_order_was_approved(session: AsyncSession) -> None:
    project, boq, order = await _bill_with_order(session)
    await ChangeOrderService(session)._write_budget_delta_row(
        order_id=order.id, project_id_uuid=project.id, code="CO-1", cost_impact=D("10000"), currency="EUR"
    )
    await FinanceService(session).seed_budget_from_boq(project.id, boq.id)
    rows = (await session.execute(select(ProjectBudget).where(ProjectBudget.project_id == project.id))).scalars().all()
    assert sum((D(str(r.revised_budget)) for r in rows), D("0")) == TOTAL
    assert sum((D(str(r.original_budget)) for r in rows), D("0")) == D("100000")


async def test_kpis_over_positions_leave_headers_out(session: AsyncSession) -> None:
    project, boq, _ = await _bill_with_order(session)
    bound = _bind_boq_position()
    stmt = select(bound.fields["total"].expr).select_from(Position)
    for target, onclause in bound.joins:
        stmt = stmt.join(target, onclause)
    totals = (await session.execute(stmt.where(bound.project_column == project.id, *bound.where))).scalars().all()
    assert sorted(D(str(t)) for t in totals) == [D("10000"), D("100000")]

    rows = (await session.execute(select(Position).where(Position.boq_id == boq.id))).scalars().all()
    kpis = compute_kpis({"positions": [_position_dict(p) for p in rows], "markups": []})
    assert kpis["unpriced"].position_ids == []


async def test_every_saved_position_field_reaches_the_response() -> None:
    """A field the response schema shares with the table must be passed by the builder."""
    columns = {c.key for c in Position.__mapper__.column_attrs}
    sample = {
        "quantity": "2",
        "net_quantity": "1.5",
        "quantity_factor": "1.1",
        "unit_rate": "3",
        "total": "6",
        "net_cost_rate": "1",
        "target_rate": "2",
        "sale_rate": "4",
        "confidence": "0.5",
        "risk_dispersion": "0.2",
        "classification": {"din276": "300"},
        "cad_element_ids": ["e1"],
        "metadata_": {"k": "v"},
        "sort_order": 7,
        "version": 3,
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-02T00:00:00Z",
    }
    ids = {"id", "boq_id", "parent_id", "link_group_id", "norm_id", "image_document_id", "cost_code_id", "wbs_id"}
    row = {name: sample.get(name, str(uuid.uuid4()) if name in ids else f"{name} value") for name in columns}
    response = build_position_response(SimpleNamespace(**row))
    # Computed for single reads only, see the builder's docstring.
    derived = {"linked_instance_count", "cost_item_id"}
    for name in PositionResponse.model_fields.keys() - derived:
        column = "metadata_" if name == "metadata" else name
        assert column in columns, f"{name} has no column: pass it or list it as derived"
        assert name in response.model_fields_set, f"{name} is saved but never returned"
        assert getattr(response, name) is not None, name
