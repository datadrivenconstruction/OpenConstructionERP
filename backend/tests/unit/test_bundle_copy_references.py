"""Imported rows do not point at cost lines, orders or contracts of another project."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, select

from app.modules.boq.models import BOQ, Position
from app.modules.changeorders.models import ChangeOrder, ChangeOrderItem
from app.modules.costmodel.models import BudgetLine, ControlAccount, CostLine
from app.modules.projects.bundle_import import import_bundle
from app.modules.schedule.models import Activity, Schedule
from app.modules.schedule_advanced.models import Calendar
from app.modules.tendering.models import TenderPackage
from app.modules.variations.models import VariationOrder
from tests.unit.test_bundle_carries_the_whole_project import (
    _add,
    _bundle,
    _rows,
    _seed,
    session,  # noqa: F401 - the fixture
)


async def _seed_links(session, *, stray: bool):  # noqa: F811
    """A project whose rows name its own cost line and orders, or rows that are nowhere when ``stray``."""
    source = await _seed(session)
    pid = source.id
    account = ControlAccount(id=uuid.uuid4(), project_id=pid, code="300", name="Works")
    line = CostLine(id=uuid.uuid4(), project_id=pid, code="300-1")
    variation = VariationOrder(id=uuid.uuid4(), project_id=pid, code="VO-1")
    calendar = Calendar(id=uuid.uuid4(), project_id=pid, name="Site")
    await _add(session, account, line, variation, calendar)
    ids = {"account": account.id, "line": line.id, "variation": variation.id, "calendar": calendar.id}
    named = {k: uuid.uuid4() for k in ids} if stray else ids
    order = ChangeOrder(
        id=uuid.uuid4(),
        project_id=pid,
        code="CO-1",
        title="Extra",
        linked_po_ids=[str(uuid.uuid4())],
        linked_rfi_ids=[str(uuid.uuid4())],
        commitment_allocations=[{"kind": "purchase_order", "id": str(uuid.uuid4()), "amount": "5"}],
        metadata_={"variation_order_id": str(named["variation"]), "note": "kept"},
    )
    item = ChangeOrderItem(
        id=uuid.uuid4(),
        change_order_id=order.id,
        description="Door",
        cost_line_id=named["line"],
        cost_line_source="manual",
    )
    package = TenderPackage(id=uuid.uuid4(), project_id=pid, name="Facade", cost_line_id=named["line"])
    await _add(session, order, item, package)
    budget = (await _rows(session, select(BudgetLine).where(BudgetLine.project_id == pid)))[0]
    budget.cost_line_id, budget.control_account_id = named["line"], named["account"]
    boq = select(BOQ.id).where(BOQ.project_id == pid)
    position = (await _rows(session, select(Position).where(Position.boq_id.in_(boq), Position.ordinal == "01")))[0]
    position.cost_line_id = named["line"]
    schedule = select(Schedule.id).where(Schedule.project_id == pid)
    activity = (
        await _rows(session, select(Activity).where(Activity.schedule_id.in_(schedule), Activity.name == "dig"))
    )[0]
    activity.calendar_id = named["calendar"]
    await session.flush()
    session.expunge_all()
    return source, ids


async def _links(session, project_id):  # noqa: F811
    session.expire_all()
    pid = uuid.UUID(str(project_id))

    async def one(stmt):
        return (await session.execute(stmt)).one()

    order = (await _rows(session, select(ChangeOrder).where(ChangeOrder.project_id == pid)))[0]
    return {
        "budget": tuple(
            await one(
                select(BudgetLine.cost_line_id, BudgetLine.control_account_id).where(BudgetLine.project_id == pid)
            )
        ),
        "item": tuple(
            await one(
                select(ChangeOrderItem.cost_line_id, ChangeOrderItem.cost_line_source).where(
                    ChangeOrderItem.change_order_id == order.id
                )
            )
        ),
        "package": (await one(select(TenderPackage.cost_line_id).where(TenderPackage.project_id == pid)))[0],
        "position": (
            await one(
                select(Position.cost_line_id)
                .join(BOQ, BOQ.id == Position.boq_id)
                .where(BOQ.project_id == pid, Position.ordinal == "01")
            )
        )[0],
        "calendar": (
            await one(
                select(Activity.calendar_id)
                .join(Schedule, Schedule.id == Activity.schedule_id)
                .where(Schedule.project_id == pid, Activity.name == "dig")
            )
        )[0],
        "orders": (order.linked_po_ids, order.linked_rfi_ids, order.commitment_allocations),
        "variation": order.metadata_.get("variation_order_id"),
        "note": order.metadata_.get("note"),
    }


NOTHING = {
    "budget": (None, None),
    "item": (None, None),
    "package": None,
    "position": None,
    "calendar": None,
    "orders": ([], [], []),
    "variation": None,
    "note": "kept",
}


@pytest.mark.asyncio
async def test_a_copy_names_no_cost_line_or_order_of_the_source(session):  # noqa: F811
    source, _ids = await _seed_links(session, stray=False)

    result = await import_bundle(session, await _bundle(session, source), mode="new_project")

    assert await _links(session, result.project_id) == NOTHING
    assert [w for w in result.warnings if "budget_lines.cost_line_id" in w]
    assert [w for w in result.warnings if "change_orders.metadata.variation_order_id" in w]


async def _merge_back(session, source):  # noqa: F811
    raw = await _bundle(session, source)
    for model in (BOQ, Schedule, BudgetLine, ChangeOrder, TenderPackage):
        await session.execute(delete(model).where(model.project_id == source.id))
    session.expunge_all()
    return await import_bundle(session, raw, mode="merge_into_existing", target_project_id=str(source.id))


@pytest.mark.asyncio
async def test_merge_clears_ids_of_rows_the_project_does_not_have(session):  # noqa: F811
    source, _ids = await _seed_links(session, stray=True)

    await _merge_back(session, source)

    assert await _links(session, source.id) == NOTHING


@pytest.mark.parametrize("mode", ["merge", "replace"])
@pytest.mark.asyncio
async def test_ids_of_the_projects_own_rows_are_kept(session, mode):  # noqa: F811
    source, ids = await _seed_links(session, stray=False)

    if mode == "merge":
        await _merge_back(session, source)
    else:
        raw = await _bundle(session, source)
        await import_bundle(session, raw, mode="replace_existing", target_project_id=str(source.id))

    links = await _links(session, source.id)
    assert links["budget"] == (ids["line"], ids["account"])
    assert links["item"] == (ids["line"], "manual")
    assert links["package"] == links["position"] == ids["line"]
    assert links["calendar"] == ids["calendar"]
    assert links["variation"] == str(ids["variation"])
