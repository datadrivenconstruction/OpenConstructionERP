# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Accepting a chat drawing writes real takeoff measurements: geometry, quantity, unit, group, BOQ link.

Sheet at 1:100, so one metre is 72 / (0.0254 x 100) = 28.3465 PDF points.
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
from app.modules.erp_chat.actions.base import ActionContext, ActionDraft, ActionValidationError
from app.modules.erp_chat.actions.takeoff_draw import (
    TakeoffDrawAreaSpec,
    TakeoffDrawPolylineSpec,
    TakeoffPlaceCountsSpec,
)
from app.modules.projects.models import Project
from app.modules.takeoff.models import TakeoffDocument, TakeoffMeasurement
from app.modules.takeoff.service import TakeoffService
from app.modules.users.models import User

PPM = 72 / (0.0254 * 100)
PROJECT, USER = uuid.uuid4(), uuid.uuid4()


def _m(x: float, y: float) -> dict[str, float]:
    """A point given in metres, in PDF points of the 1:100 sheet."""
    return {"x": 100 + x * PPM, "y": 100 + y * PPM}


#: 10 m x 8 m room = 80 m2; an L-shaped wall run of 10 m + 5 m = 15 m; three doors.
ROOM = [_m(0, 0), _m(10, 0), _m(10, 8), _m(0, 8)]
WALL = [_m(0, 0), _m(10, 0), _m(10, 5)]
DOORS = [_m(1, 0), _m(4, 0), _m(7, 0)]


@pytest.fixture
async def env():
    engine = create_async_engine(app_engine.url)
    marks = (DwgDrawing, DwgDrawingVersion, DwgAnnotation)
    models = (User, Project, TakeoffDocument, TakeoffMeasurement, BOQ, Position, BOQQuantityHistory, *marks)
    tables = [m.__table__ for m in models]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables, checkfirst=True))
    async with AsyncSession(engine, expire_on_commit=False) as s:
        s.add(User(id=USER, email=f"{USER.hex}@draw.test", hashed_password="x"))
        await s.flush()
        s.add(Project(id=PROJECT, name="Draw Tower", owner_id=USER))
        await s.flush()
        doc = TakeoffDocument(
            filename="A-101.pdf",
            project_id=PROJECT,
            owner_id=USER,
            pages=2,
            size_bytes=1,
            page_scales={"byPage": {"1": {"pixelsPerUnit": PPM, "unitLabel": "m"}}},
        )
        bill = BOQ(project_id=PROJECT, name="Interior works")
        s.add_all([doc, bill])
        await s.flush()
        floor = Position(
            boq_id=bill.id, ordinal="01.010", description="Screed", unit="m2", quantity="0", unit_rate="20"
        )
        s.add(floor)
        await s.commit()
        bill_id = bill.id
        try:
            yield s, doc, floor
        finally:
            await s.rollback()
            for model in (TakeoffMeasurement, TakeoffDocument):
                await s.execute(delete(model).where(model.project_id == PROJECT))
            await s.execute(delete(BOQQuantityHistory).where(BOQQuantityHistory.boq_id == bill_id))
            await s.execute(delete(Position).where(Position.boq_id == bill_id))
            await s.execute(delete(BOQ).where(BOQ.project_id == PROJECT))
            await s.execute(delete(Project).where(Project.id == PROJECT))
            await s.execute(delete(User).where(User.id == USER))
            await s.commit()
    await engine.dispose()


async def _apply(spec, s, doc, shapes: list[dict], *, page: int = 1, label: str = "", position: str | None = None):
    payload = {
        "project_id": str(PROJECT),
        "document_kind": "pdf",
        "document_id": str(doc.id),
        "page": page,
        "label": label,
        "boq_position_id": position,
        "metres_per_unit": None,
        "shapes": shapes,
        "excluded": [],
    }
    draft = ActionDraft(payload=payload, fields=[], project_id=PROJECT)
    return await spec.apply(ActionContext(session=s, user_id=USER), SimpleNamespace(id=uuid.uuid4()), draft)


async def _rows(s, doc) -> list[TakeoffMeasurement]:
    return list(
        (await s.execute(select(TakeoffMeasurement).where(TakeoffMeasurement.document_id == str(doc.id)))).scalars()
    )


def _shape(type_: str, points: list[dict], **kw: object) -> dict:
    return {"id": "d0", "type": type_, "points": points, "value": None, "confidence": 0.9, "source": "S1", **kw}


@pytest.mark.asyncio
async def test_an_accepted_room_is_a_closed_area_row_a_person_could_have_drawn(env) -> None:
    s, doc, _ = env
    await _apply(TakeoffDrawAreaSpec(), s, doc, [_shape("area", ROOM)], label="Floor finish")
    [row] = await _rows(s, doc)
    assert (row.type, row.page, row.group_name, row.review_status) == ("area", 1, "Floor finish", "confirmed")
    assert row.measurement_unit == "m2" and float(row.measurement_value) == pytest.approx(80.0, rel=1e-6)
    assert float(row.scale_pixels_per_unit) == pytest.approx(PPM) and row.metadata_["scale_calibrated"] is True
    assert len(row.points) == 4


@pytest.mark.asyncio
async def test_a_wall_run_is_a_polyline_with_its_length_and_doors_are_one_count_row(env) -> None:
    s, doc, _ = env
    await _apply(TakeoffDrawPolylineSpec(), s, doc, [_shape("polyline", WALL)], label="Partition")
    await _apply(TakeoffPlaceCountsSpec(), s, doc, [_shape("count", DOORS, count=3)], label="Doors")
    rows = {r.group_name: r for r in await _rows(s, doc)}
    wall, doors = rows["Partition"], rows["Doors"]
    assert wall.measurement_unit == "m" and float(wall.measurement_value) == pytest.approx(15.0, rel=1e-6)
    assert float(wall.perimeter) == pytest.approx(15.0, rel=1e-6)
    assert (doors.type, doors.count_value, float(doors.measurement_value)) == ("count", 3, 3.0)
    assert len(doors.points) == 3


@pytest.mark.asyncio
async def test_the_drawn_area_links_to_a_position_and_fills_its_quantity(env) -> None:
    s, doc, floor = env
    applied = await _apply(
        TakeoffDrawAreaSpec(), s, doc, [_shape("area", ROOM)], label="Floor finish", position=str(floor.id)
    )
    [row] = await _rows(s, doc)
    assert row.linked_boq_position_id == str(floor.id)
    assert applied.after_state["boq_position_id"] == str(floor.id)

    # The same "link and push quantity" a person runs from the measurement list.
    await TakeoffService(s).link_measurement_to_boq(row.id, str(floor.id), push_quantity=True)
    await s.refresh(floor)
    assert float(floor.quantity) == pytest.approx(80.0, rel=1e-4)


@pytest.mark.asyncio
async def test_a_length_on_an_uncalibrated_page_is_refused_until_the_page_is_calibrated(env) -> None:
    s, doc, _ = env
    with pytest.raises(ActionValidationError) as exc:
        await _apply(TakeoffDrawAreaSpec(), s, doc, [_shape("area", ROOM)], page=2)
    assert exc.value.code == "draw_needs_scale" and await _rows(s, doc) == []
    # Counts need no scale.
    await _apply(TakeoffPlaceCountsSpec(), s, doc, [_shape("count", DOORS, count=3)], page=2)

    # The person calibrates page 2 to 1:50 and accepts again: the new scale measures it.
    doc.page_scales = {"byPage": {**doc.page_scales["byPage"], "2": {"pixelsPerUnit": PPM * 2, "unitLabel": "m"}}}
    await s.flush()
    await _apply(TakeoffDrawAreaSpec(), s, doc, [_shape("area", ROOM)], page=2)
    areas = [r for r in await _rows(s, doc) if r.type == "area"]
    # Twice the points per metre on the same drawing: a quarter of the area.
    assert len(areas) == 1 and float(areas[0].measurement_value) == pytest.approx(20.0, rel=1e-6)
