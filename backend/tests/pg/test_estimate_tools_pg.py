# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""PG: live measurement link with history (T10), pricing mode per position, layouts, moves, trade wizard.

Gated by ``OE_TEST_DB=pg`` (see conftest).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.modules.boq.layouts import LayoutService
from app.modules.boq.measurement_link import CHANGED, SKIPPED_LOCKED, UNCHANGED, MeasurementLinkService
from app.modules.boq.models import BOQ, Position
from app.modules.boq.pricing_mode import (
    MODE_BUILDUP,
    MODE_UNIT_PRICE,
    PricingModeService,
    client_view_row,
)
from app.modules.boq.schemas import PositionUpdate
from app.modules.boq.section_move import move_position
from app.modules.boq.service import BOQService
from app.modules.boq.trade_templates import get_trade_template
from app.modules.boq.trade_wizard import create_boq_from_trade_template
from app.modules.takeoff.models import TakeoffMeasurement
from tests.pg.tender_award_fixtures import _bill, _project

pytestmark = pytest.mark.asyncio

RESOURCES = [
    {"type": "labor", "unit": "h", "quantity": "2", "unit_rate": "40", "name": "Finisher"},
    {"type": "equipment", "unit": "h", "quantity": "0.5", "unit_rate": "60", "name": "Compactor"},
    {"type": "material", "unit": "m3", "quantity": "0.1", "unit_rate": "150", "name": "Concrete"},
]


async def _measurement(session, project, position, value: str) -> TakeoffMeasurement:
    row = TakeoffMeasurement(
        project_id=project.id,
        document_id=f"doc-{uuid.uuid4().hex[:8]}",
        page=1,
        type="area",
        group_name="Lawn",
        annotation="Lawn north",
        points=[{"x": 0, "y": 0}, {"x": 10, "y": 0}, {"x": 10, "y": 10}],
        measurement_value=Decimal(value),
        measurement_unit="m2",
        scale_pixels_per_unit=100.0,
        linked_boq_position_id=str(position.id),
        created_by="tester",
    )
    session.add(row)
    await session.flush()
    return row


async def test_t10_editing_the_shape_updates_the_quantity_and_keeps_history(pg_session) -> None:
    project = await _project(pg_session)
    boq, pos = await _bill(pg_session, project, [("lawn", "01", "Lawn", "m2", None)])
    lawn = pos["lawn"]
    lawn.quantity, lawn.unit_rate, lawn.total = "0", "10", "0"
    await pg_session.flush()
    measurement = await _measurement(pg_session, project, lawn, "100")
    links = MeasurementLinkService(pg_session)

    first = await links.sync_boq(boq.id, user_id=str(uuid.uuid4()))
    assert first["counts"] == {CHANGED: 1}
    await pg_session.refresh(lawn)
    assert Decimal(lawn.quantity) == Decimal("100")
    assert Decimal(lawn.total) == Decimal("1000")

    measurement.measurement_value = Decimal("112.4")
    await pg_session.flush()
    second = await links.sync_boq(boq.id)
    assert second["changed"] == [{"position_id": str(lawn.id), "old_quantity": "100", "new_quantity": "112.4"}]
    await pg_session.refresh(lawn)
    assert Decimal(lawn.quantity) == Decimal("112.4")
    assert Decimal(lawn.total) == Decimal("1124")

    again = await links.sync_boq(boq.id)
    assert again["counts"] == {UNCHANGED: 1}

    history = await links.history(lawn.id)
    assert [(h.old_quantity, h.new_quantity) for h in history] == [("100", "112.4"), ("0", "100")]
    assert {h.source_ref for h in history} == {str(measurement.id)}


async def test_t10_a_locked_bill_keeps_its_approved_quantity(pg_session) -> None:
    project = await _project(pg_session)
    boq, pos = await _bill(pg_session, project, [("lawn", "01", "Lawn", "m2", None)], locked=True)
    await _measurement(pg_session, project, pos["lawn"], "999")

    result = await MeasurementLinkService(pg_session).sync_boq(boq.id)

    assert result["counts"] == {SKIPPED_LOCKED: 1}
    await pg_session.refresh(pos["lawn"])
    assert Decimal(pos["lawn"].quantity) == Decimal("10")
    assert await MeasurementLinkService(pg_session).history(pos["lawn"].id) == []


async def _priced_position(session, project) -> Position:
    boq, pos = await _bill(session, project, [("drive", "01", "Driveway", "m2", None)])
    drive = pos["drive"]
    drive.metadata_ = {"resources": [dict(r) for r in RESOURCES]}
    drive.unit_rate, drive.quantity, drive.total = "999", "10", "9990"
    await session.flush()
    return drive


async def test_switching_pricing_mode_keeps_both_prices_apart(pg_session) -> None:
    project = await _project(pg_session)
    drive = await _priced_position(pg_session, project)
    svc = PricingModeService(pg_session)

    built = await svc.switch(drive.id, MODE_BUILDUP)
    assert Decimal(built.unit_rate) == Decimal("125")
    assert Decimal(built.total) == Decimal("1250")
    assert built.metadata_["pricing_mode"] == MODE_BUILDUP

    quoted = await svc.switch(drive.id, MODE_UNIT_PRICE, unit_rate="140", source={"kind": "subcontractor_quote"})
    assert Decimal(quoted.unit_rate) == Decimal("140")
    assert quoted.metadata_["unit_price_source"] == {"kind": "subcontractor_quote"}
    assert len(quoted.metadata_["resources"]) == 3, "the build-up stays parked on the position"

    back = await svc.switch(drive.id, MODE_BUILDUP)
    assert Decimal(back.unit_rate) == Decimal("125")
    assert "unit_price_source" not in back.metadata_


async def test_a_quoted_price_is_not_rederived_from_parked_resources(pg_session) -> None:
    project = await _project(pg_session)
    drive = await _priced_position(pg_session, project)
    await PricingModeService(pg_session).switch(drive.id, MODE_UNIT_PRICE, unit_rate="140")

    updated = await BOQService(pg_session).update_position(drive.id, PositionUpdate(quantity=20))

    assert Decimal(updated.unit_rate) == Decimal("140")
    assert Decimal(updated.total) == Decimal("2800")
    assert [r["unit_rate"] for r in updated.metadata_["resources"]] == ["40", "60", "150"], "resources were rescaled"


async def test_buildup_needs_resources_and_a_locked_bill_refuses(pg_session) -> None:
    project = await _project(pg_session)
    boq, pos = await _bill(pg_session, project, [("a", "01", "Plain", "m2", None)])
    with pytest.raises(HTTPException) as exc:
        await PricingModeService(pg_session).switch(pos["a"].id, MODE_BUILDUP)
    assert exc.value.status_code == 422

    drive = await _priced_position(pg_session, project)
    boq_row = await pg_session.get(BOQ, drive.boq_id)
    boq_row.is_locked = True
    await pg_session.flush()
    with pytest.raises(HTTPException) as locked:
        await PricingModeService(pg_session).switch(drive.id, MODE_UNIT_PRICE, unit_rate="1")
    assert locked.value.status_code == 409


async def test_the_client_view_of_a_built_up_position_shows_no_hours(pg_session) -> None:
    project = await _project(pg_session)
    drive = await _priced_position(pg_session, project)
    built = await PricingModeService(pg_session).switch(drive.id, MODE_BUILDUP)
    row = client_view_row(built)
    assert row["unit_rate"] == "125.0000" or Decimal(row["unit_rate"]) == Decimal("125")
    assert "labor" not in repr(row) and "Finisher" not in repr(row)


async def test_layouts_are_saved_applied_and_shared(pg_session) -> None:
    project = await _project(pg_session)
    boq_a, _ = await _bill(pg_session, project, [("a", "01", "A", "m2", None)])
    boq_b, _ = await _bill(pg_session, project, [("b", "01", "B", "m2", None)])
    boq_a.metadata_ = {
        "custom_columns": [
            {"name": "sub_quote", "display_name": "Sub quote", "column_type": "number"},
            {"name": "markup_pct", "display_name": "Markup %", "column_type": "number"},
        ]
    }
    boq_b.metadata_ = {"custom_columns": [{"name": "markup_pct", "display_name": "Mine", "column_type": "number"}]}
    await pg_session.flush()
    svc = LayoutService(pg_session)
    owner, other = str(uuid.uuid4()), str(uuid.uuid4())

    layout = await svc.save_from_boq(owner, boq_a.id, "Company bid layout", shared=False)
    assert [c["name"] for c in layout.columns] == ["sub_quote", "markup_pct"]
    assert [row.id for row in await svc.list_visible(other)] == []
    with pytest.raises(HTTPException):
        await svc.get(layout.id, other)

    again = await svc.save_from_boq(owner, boq_a.id, "Company bid layout", shared=True)
    assert again.id == layout.id and again.shared is True
    assert [row.id for row in await svc.list_visible(other)] == [layout.id]

    result = await svc.apply(other, layout.id, boq_b.id)
    assert result["added"] == ["sub_quote"] and result["kept"] == ["markup_pct"]
    await pg_session.refresh(boq_b)
    cols = boq_b.metadata_["custom_columns"]
    assert [c["name"] for c in cols] == ["markup_pct", "sub_quote"] and cols[0]["display_name"] == "Mine"

    with pytest.raises(HTTPException):
        await svc.delete(layout.id, other)
    await svc.delete(layout.id, owner)


async def test_dragging_a_section_moves_its_subtree_and_persists_the_order(pg_session) -> None:
    project = await _project(pg_session)
    boq, pos = await _bill(
        pg_session,
        project,
        [
            ("s1", "01", "Demolition", "", None),
            ("a", "01.01", "Clear", "m2", "s1"),
            ("s2", "02", "Hardscape", "", None),
            ("b", "02.01", "Pave", "m2", "s2"),
            ("s3", "03", "Softscape", "", None),
        ],
    )
    for i, key in enumerate(("s1", "a", "s2", "b", "s3")):
        pos[key].sort_order = i
    await pg_session.flush()

    await move_position(pg_session, boq.id, pos["s3"].id, None, 0)
    await move_position(pg_session, boq.id, pos["a"].id, pos["s2"].id, 1)

    rows = (
        await pg_session.execute(
            select(Position.id, Position.parent_id).where(Position.boq_id == boq.id).order_by(Position.sort_order)
        )
    ).all()
    order = [r[0] for r in rows]
    assert order == [pos[k].id for k in ("s3", "s1", "s2", "b", "a")]
    await pg_session.refresh(pos["a"])
    assert pos["a"].parent_id == pos["s2"].id

    with pytest.raises(HTTPException) as cyc:
        await move_position(pg_session, boq.id, pos["s2"].id, pos["b"].id, 0)
    assert cyc.value.status_code in (400, 422)


async def test_the_trade_wizard_builds_sections_and_nested_subsections(pg_session) -> None:
    project = await _project(pg_session)
    template = get_trade_template("trade_landscape")
    boq = await create_boq_from_trade_template(pg_session, project.id, template, "Backyard")

    rows = (await pg_session.execute(select(Position).where(Position.boq_id == boq.id))).scalars().all()
    assert len(rows) == template.section_count + template.subsection_count
    assert all(r.unit == "section" for r in rows)
    tops = [r for r in rows if r.parent_id is None]
    assert [r.description for r in sorted(tops, key=lambda r: r.sort_order)][:2] == ["Demolition", "Hardscape"]
    hardscape = next(r for r in tops if r.description == "Hardscape")
    assert {r.ordinal for r in rows if r.parent_id == hardscape.id} == {f"02.0{i}" for i in range(1, 6)}
    assert boq.name == "Backyard" and boq.metadata_["trade_template_id"] == "trade_landscape"
