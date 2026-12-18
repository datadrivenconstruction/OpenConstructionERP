# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Accepting a chat drawing on a DWG writes the same rows the viewer's own tools write.

``MANUAL`` holds what ``DxfViewer`` and ``DwgTakeoffPage`` send for a hand-drawn mark. The drawing
is in millimetres, so a 10 m x 8 m room is 10000 x 8000 drawing units.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.database import Base
from app.database import engine as app_engine
from app.modules.boq.models import BOQ, Position
from app.modules.boq.quantity_history_models import BOQQuantityHistory
from app.modules.dwg_takeoff.models import DwgAnnotation, DwgDrawing, DwgDrawingVersion
from app.modules.dwg_takeoff.schemas import DwgAnnotationCreate
from app.modules.dwg_takeoff.service import DwgTakeoffService
from app.modules.erp_chat.actions.base import ActionContext, ActionDraft
from app.modules.erp_chat.actions.takeoff_draw import (
    TakeoffDrawAreaSpec,
    TakeoffDrawPolylineSpec,
    TakeoffPlaceCountsSpec,
)
from app.modules.projects.models import Project
from app.modules.users.models import User

PROJECT, USER = uuid.uuid4(), uuid.uuid4()


def _p(x: float, y: float) -> dict[str, float]:
    return {"x": x, "y": y}


ROOM = [_p(0, 0), _p(10000, 0), _p(10000, 8000), _p(0, 8000)]
WALL = [_p(0, 0), _p(10000, 0), _p(10000, 5000)]
EDGE = [_p(0, 0), _p(10000, 0)]
DOORS = [_p(1000, 0), _p(4000, 0), _p(7000, 0)]

#: What the viewer posts for the same strokes: raw drawing units, its own layers.
MANUAL = {
    "area": {"points": ROOM, "value": 80_000_000.0, "unit": "m\u00b2", "layer": "ANNOTATIONS"},
    "polyline": {"points": WALL, "value": 15_000.0, "unit": "m", "layer": "USER_MARKUP"},
    "distance": {"points": EDGE, "value": 10_000.0, "unit": "m", "layer": "ANNOTATIONS"},
    "count": {"points": DOORS[:1], "value": 1.0, "unit": "nr", "layer": "USER_MARKUP"},
}


@pytest.fixture
async def env():
    engine = create_async_engine(app_engine.url)
    models = (User, Project, DwgDrawing, DwgDrawingVersion, DwgAnnotation, BOQ, Position, BOQQuantityHistory)
    tables = [m.__table__ for m in models]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables, checkfirst=True))
    async with AsyncSession(engine, expire_on_commit=False) as s:
        s.add(User(id=USER, email=f"{USER.hex}@dwgdraw.test", hashed_password="x"))
        await s.flush()
        s.add(Project(id=PROJECT, name="Draw Tower", owner_id=USER))
        await s.flush()
        drawing = DwgDrawing(
            project_id=PROJECT,
            name="A-101",
            filename="A-101.dwg",
            file_format="dwg",
            file_path="a.dwg",
            created_by=str(USER),
        )
        bill = BOQ(project_id=PROJECT, name="Interior works")
        s.add_all([drawing, bill])
        await s.flush()
        s.add(DwgDrawingVersion(drawing_id=drawing.id, version_number=1, units="mm"))
        line = Position(boq_id=bill.id, ordinal="01.010", description="Screed", unit="m2", quantity="0", unit_rate="20")
        s.add(line)
        await s.commit()
        bill_id, drawing_id = bill.id, drawing.id
        try:
            yield s, drawing, line
        finally:
            await s.rollback()
            await s.execute(delete(DwgAnnotation).where(DwgAnnotation.drawing_id == drawing_id))
            await s.execute(delete(DwgDrawingVersion).where(DwgDrawingVersion.drawing_id == drawing_id))
            await s.execute(delete(DwgDrawing).where(DwgDrawing.id == drawing_id))
            await s.execute(delete(BOQQuantityHistory).where(BOQQuantityHistory.boq_id == bill_id))
            await s.execute(delete(Position).where(Position.boq_id == bill_id))
            await s.execute(delete(BOQ).where(BOQ.id == bill_id))
            await s.execute(delete(Project).where(Project.id == PROJECT))
            await s.execute(delete(User).where(User.id == USER))
            await s.commit()
    await engine.dispose()


async def _accept(spec, s, drawing, type_: str, points: list[dict], position: str | None = None):
    shape = {"id": "d0", "type": type_, "points": points, "value": None, "confidence": 0.9, "source": "L1"}
    payload = {
        "project_id": str(PROJECT),
        "document_kind": "dwg",
        "document_id": str(drawing.id),
        "page": 0,
        "label": "",
        "boq_position_id": position,
        "metres_per_unit": 0.001,
        "shapes": [shape],
        "excluded": [],
    }
    draft = ActionDraft(payload=payload, fields=[], project_id=PROJECT)
    return await spec.apply(ActionContext(session=s, user_id=USER), SimpleNamespace(id=uuid.uuid4()), draft)


async def _marks(s, drawing) -> list[DwgAnnotation]:
    stmt = select(DwgAnnotation).where(DwgAnnotation.drawing_id == drawing.id).order_by(DwgAnnotation.created_at)
    return list((await s.execute(stmt)).scalars())


def _facts(a: DwgAnnotation) -> dict:
    return {
        "type": a.annotation_type,
        "points": a.geometry["points"],
        "value": float(a.measurement_value),
        "unit": a.measurement_unit,
        "layer": a.layer_name,
        "thickness": float(a.thickness),
        "scale_override": a.scale_override,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("spec", "shape", "points", "mark"),
    [
        (TakeoffDrawAreaSpec, "area", ROOM, "area"),
        (TakeoffDrawPolylineSpec, "polyline", WALL, "polyline"),
        (TakeoffDrawPolylineSpec, "polyline", EDGE, "distance"),
        (TakeoffPlaceCountsSpec, "count", DOORS[:1], "count"),
    ],
)
async def test_an_accepted_mark_equals_the_hand_drawn_one(env, spec, shape, points, mark) -> None:
    s, drawing, _ = env
    await _accept(spec(), s, drawing, shape, points)
    by_hand = MANUAL[mark]
    await DwgTakeoffService(s).create_annotation(
        DwgAnnotationCreate(
            project_id=PROJECT,
            drawing_id=drawing.id,
            annotation_type=mark,
            geometry={"points": by_hand["points"]},
            layer_name=by_hand["layer"],
            measurement_value=by_hand["value"],
            measurement_unit=by_hand["unit"],
            thickness=2,
            line_width=2,
        ),
        str(USER),
    )
    from_chat, drawn = await _marks(s, drawing)
    if from_chat.metadata_.get("chat_action") is None:
        from_chat, drawn = drawn, from_chat
    assert _facts(from_chat) == _facts(drawn)


@pytest.mark.asyncio
async def test_three_counted_doors_are_three_markers(env) -> None:
    s, drawing, _ = env
    await _accept(TakeoffPlaceCountsSpec(), s, drawing, "count", DOORS)
    marks = await _marks(s, drawing)
    assert [(m.annotation_type, float(m.measurement_value)) for m in marks] == [("count", 1.0)] * 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("spec", "shape", "points", "quantity", "unit"),
    [
        (TakeoffDrawAreaSpec, "area", ROOM, 80.0, "m2"),
        (TakeoffDrawPolylineSpec, "polyline", WALL, 15.0, "m"),
        (TakeoffPlaceCountsSpec, "count", DOORS, 3.0, "pcs"),
    ],
)
async def test_linking_a_mark_fills_the_position_in_real_units(env, spec, shape, points, quantity, unit) -> None:
    s, drawing, line = env
    line.unit = unit
    await s.flush()
    await _accept(spec(), s, drawing, shape, points, position=str(line.id))
    marks = await _marks(s, drawing)
    assert {m.linked_boq_position_id for m in marks} == {str(line.id)}
    await DwgTakeoffService(s).link_annotation_to_boq(marks[0].id, str(line.id), push_quantity=True)
    await s.refresh(line)
    assert float(line.quantity) == pytest.approx(quantity)
    assert float(line.total) == pytest.approx(quantity * 20)


@pytest.mark.asyncio
async def test_the_drawing_scale_and_a_detail_scale_both_count(env) -> None:
    s, drawing, line = env
    drawing.scale_denominator = 2
    await s.flush()
    await _accept(TakeoffDrawAreaSpec(), s, drawing, "area", ROOM)
    [mark] = await _marks(s, drawing)
    service = DwgTakeoffService(s)
    await service.link_annotation_to_boq(mark.id, str(line.id), push_quantity=True)
    await s.refresh(line)
    assert float(line.quantity) == pytest.approx(320.0)  # 80 m2 x 2 x 2
    mark.scale_override = 5
    await s.flush()
    await service.link_annotation_to_boq(mark.id, str(line.id), push_quantity=True)
    await s.refresh(line)
    assert float(line.quantity) == pytest.approx(2000.0)  # the mark's own scale wins: 80 x 25
