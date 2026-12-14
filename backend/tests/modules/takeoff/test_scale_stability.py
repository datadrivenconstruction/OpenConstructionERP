# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Stored takeoff values follow the page calibration and nothing else (RFC 38 R7, R8, R11).

T3: a measurement stamped with the viewer default is re-derived from its stored points when
the page is calibrated, and a later edit never lets a stale per-row ratio outvote the page.
T4: reload three times, change the scale, revert: the values are identical.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.database import Base
from app.database import engine as app_engine
from app.modules.projects.models import Project
from app.modules.takeoff import scale_math as sm
from app.modules.takeoff.models import TakeoffDocument, TakeoffMeasurement
from app.modules.takeoff.schemas import PointSchema, TakeoffMeasurementCreate, TakeoffMeasurementUpdate
from app.modules.takeoff.service import TakeoffService
from app.modules.users.models import User

PROJECT = uuid.uuid4()
USER = uuid.uuid4()
SQ_FT = 0.3048**2
DRAWING_PPU = sm.ppu_from_ratio(sm.PRESET_RATIOS['1/4" = 1\'-0"'])
ROUGH_PPU = 66.16797659966576
POINTS = [
    (684.56, 817.38),
    (1020.14, 817.38),
    (1021.16, 848.64),
    (1012.76, 848.64),
    (1012.76, 920.52),
    (1017.92, 920.52),
    (1017.92, 946.86),
    (982.04, 946.86),
    (982.04, 1211.34),
    (684.56, 1211.04),
]


def _scales(ppu: float) -> dict:
    return {
        "byPage": {"1": {"pixelsPerUnit": ppu, "unitLabel": "m"}},
        "defaultScale": {"pixelsPerUnit": 100, "unitLabel": "m"},
    }


@pytest.fixture
async def session():
    engine = create_async_engine(app_engine.url)
    tables = [User.__table__, Project.__table__, TakeoffDocument.__table__, TakeoffMeasurement.__table__]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables, checkfirst=True))
    async with AsyncSession(engine, expire_on_commit=False) as s:
        s.add(User(id=USER, email=f"{USER.hex}@takeoff-scale.test", hashed_password="x"))
        await s.flush()
        s.add(Project(id=PROJECT, name=f"takeoff-scale-{PROJECT.hex[:6]}", owner_id=USER))
        await s.flush()
        await s.commit()
        try:
            yield s
        finally:
            await s.rollback()
            await s.execute(delete(TakeoffMeasurement).where(TakeoffMeasurement.project_id == PROJECT))
            await s.execute(delete(TakeoffDocument).where(TakeoffDocument.project_id == PROJECT))
            await s.execute(delete(Project).where(Project.id == PROJECT))
            await s.execute(delete(User).where(User.id == USER))
            await s.commit()
    await engine.dispose()


async def _doc(session: AsyncSession) -> TakeoffDocument:
    doc = TakeoffDocument(filename="plan.pdf", project_id=PROJECT, owner_id=USER, pages=1, size_bytes=1)
    session.add(doc)
    await session.flush()
    return doc


def _area(doc: TakeoffDocument, ppu: float | None) -> TakeoffMeasurementCreate:
    return TakeoffMeasurementCreate(
        project_id=PROJECT,
        document_id=str(doc.id),
        page=1,
        type="area",
        points=[PointSchema(x=x, y=y) for x, y in POINTS],
        scale_pixels_per_unit=ppu,
    )


def _sf(row: TakeoffMeasurement) -> float:
    return float(row.measurement_value) / SQ_FT


async def _reload(service: TakeoffService, doc: TakeoffDocument) -> list[float]:
    # A reload reads what the database stored, not what the session still holds in memory.
    await service.session.flush()
    rows = await service.list_measurements(PROJECT, document_id=str(doc.id))
    for r in rows:
        await service.session.refresh(r)
    return [float(r.measurement_value) for r in rows]


@pytest.mark.asyncio
async def test_t3_calibration_rederives_a_row_stamped_with_the_viewer_default(session):
    service = TakeoffService(session)
    doc = await _doc(session)
    row = await service.create_measurement(_area(doc, 100.0), created_by=str(USER))
    assert _sf(row) == pytest.approx(130.8, abs=0.1)

    await service.set_document_page_scales(str(doc.id), _scales(DRAWING_PPU))
    await session.refresh(row)
    assert _sf(row) == pytest.approx(375.0, rel=0.02)
    assert row.scale_id == sm.scale_id(DRAWING_PPU)
    assert row.version == 2


@pytest.mark.asyncio
async def test_t3_a_stale_row_ratio_does_not_outvote_the_page_on_edit(session):
    service = TakeoffService(session)
    doc = await _doc(session)
    await service.set_document_page_scales(str(doc.id), _scales(DRAWING_PPU))
    row = await service.create_measurement(_area(doc, 100.0), created_by=str(USER))
    # The create carried the stale default; the next geometry edit has no ratio of its own.
    edit = TakeoffMeasurementUpdate(points=[PointSchema(x=x, y=y) for x, y in POINTS])
    row = await service.update_measurement(row.id, edit)
    assert _sf(row) == pytest.approx(375.0, rel=0.02)
    assert row.scale_pixels_per_unit == DRAWING_PPU


@pytest.mark.asyncio
async def test_create_without_a_ratio_inherits_the_page_calibration(session):
    service = TakeoffService(session)
    doc = await _doc(session)
    await service.set_document_page_scales(str(doc.id), _scales(DRAWING_PPU))
    row = await service.create_measurement(_area(doc, None), created_by=str(USER))
    assert _sf(row) == pytest.approx(375.0, rel=0.02)
    assert row.scale_source == "inherited"


@pytest.mark.asyncio
async def test_t4_reload_x3_scale_change_revert_gives_identical_values(session):
    service = TakeoffService(session)
    doc = await _doc(session)
    await service.set_document_page_scales(str(doc.id), _scales(DRAWING_PPU))
    await service.create_measurement(_area(doc, DRAWING_PPU), created_by=str(USER))
    baseline = await _reload(service, doc)

    for _ in range(3):
        # A reload re-sends the unchanged page scales: nothing may move.
        await service.set_document_page_scales(str(doc.id), _scales(DRAWING_PPU))
        assert service.last_rescaled == []
        assert await _reload(service, doc) == baseline

    await service.set_document_page_scales(str(doc.id), _scales(ROUGH_PPU))
    changed = await _reload(service, doc)
    assert changed != baseline
    assert changed[0] / SQ_FT == pytest.approx(298.7, abs=0.1)

    await service.set_document_page_scales(str(doc.id), _scales(DRAWING_PPU))
    assert await _reload(service, doc) == baseline


@pytest.mark.asyncio
async def test_r11_stale_patch_is_refused_with_409(session):
    service = TakeoffService(session)
    doc = await _doc(session)
    row = await service.create_measurement(_area(doc, DRAWING_PPU), created_by=str(USER))
    assert row.version == 1
    row = await service.update_measurement(row.id, TakeoffMeasurementUpdate(annotation="first", version=1))
    assert row.version == 2
    with pytest.raises(HTTPException) as exc:
        await service.update_measurement(row.id, TakeoffMeasurementUpdate(annotation="stale", version=1))
    assert exc.value.status_code == 409
    assert exc.value.detail["current_version"] == 2
    row = await service.update_measurement(row.id, TakeoffMeasurementUpdate(annotation="second", version=2))
    assert row.annotation == "second"
    assert row.version == 3


@pytest.mark.asyncio
async def test_r6_holes_in_metadata_are_subtracted_on_the_server(session):
    service = TakeoffService(session)
    doc = await _doc(session)
    outer = [PointSchema(x=0, y=0), PointSchema(x=100, y=0), PointSchema(x=100, y=100), PointSchema(x=0, y=100)]
    hole = [{"x": 10, "y": 10}, {"x": 30, "y": 10}, {"x": 30, "y": 30}, {"x": 10, "y": 30}]
    data = TakeoffMeasurementCreate(
        project_id=PROJECT,
        document_id=str(doc.id),
        type="area",
        points=outer,
        scale_pixels_per_unit=10.0,
        metadata={"holes": [hole]},
    )
    row = await service.create_measurement(data, created_by=str(USER))
    assert float(row.measurement_value) == pytest.approx(96.0)
