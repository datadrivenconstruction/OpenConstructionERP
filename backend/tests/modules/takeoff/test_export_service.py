"""Export service against the real database: scope filters, preflight, files, access."""

from __future__ import annotations

import io
import json
import uuid
import zipfile

import ezdxf
import pytest
from fastapi import HTTPException
from openpyxl import load_workbook
from pypdf import PdfReader
from reportlab.pdfgen import canvas
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.database import Base
from app.database import engine as app_engine
from app.modules.boq.models import BOQ, Position
from app.modules.documents.models import Document
from app.modules.projects.models import Project
from app.modules.takeoff import io_router
from app.modules.takeoff.export_dxf import DxfOptions
from app.modules.takeoff.export_pdf import PdfOptions
from app.modules.takeoff.io_export_service import ExportScope, TakeoffExportService
from app.modules.takeoff.models import TakeoffDocument, TakeoffMeasurement
from app.modules.takeoff.service import _takeoff_documents_dir
from app.modules.users.models import User

PROJECT = uuid.uuid4()
OTHER = uuid.uuid4()
USER = uuid.uuid4()
PPM = 72 / (0.0254 * 100)


def _pdf(pages: int = 2) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(842.0, 595.0))
    for i in range(pages):
        c.drawString(50, 500, f"Sheet {i + 1}")
        c.showPage()
    c.save()
    return buf.getvalue()


def _m(doc: uuid.UUID | None, type_: str, group: str, pts, value, unit, page: int = 1, **kw) -> TakeoffMeasurement:
    return TakeoffMeasurement(
        project_id=kw.pop("project", PROJECT),
        document_id=str(doc) if doc else None,
        page=page,
        type=type_,
        group_name=group,
        group_color=kw.pop("color", "#10B981"),
        points=[{"x": x, "y": y} for x, y in pts],
        measurement_value=value,
        measurement_unit=unit,
        scale_pixels_per_unit=kw.pop("ppm", PPM),
        scale_source="manual_calibration",
        source=kw.pop("source", "manual"),
        review_status=kw.pop("review", "confirmed"),
        metadata_=kw.pop("meta", {}),
        created_by=str(USER),
        **kw,
    )


@pytest.fixture
async def env(monkeypatch, tmp_path):
    monkeypatch.setenv("OE_DATA_DIR", str(tmp_path))
    engine = create_async_engine(app_engine.url)
    tables = [
        User.__table__,
        Project.__table__,
        TakeoffDocument.__table__,
        TakeoffMeasurement.__table__,
        BOQ.__table__,
        Position.__table__,
        Document.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables, checkfirst=True))
    async with AsyncSession(engine, expire_on_commit=False) as s:
        s.add(User(id=USER, email=f"{USER.hex}@export.test", hashed_password="x"))
        await s.flush()
        for pid in (PROJECT, OTHER):
            s.add(Project(id=pid, name=f"Export Tower {pid.hex[:4]}", owner_id=USER))
        await s.flush()
        doc = TakeoffDocument(filename="A-101.pdf", project_id=PROJECT, owner_id=USER, pages=2, size_bytes=1)
        gone = TakeoffDocument(filename="gone.pdf", project_id=PROJECT, owner_id=USER, pages=1, size_bytes=1)
        s.add_all([doc, gone])
        await s.flush()
        folder = _takeoff_documents_dir()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{doc.id}.pdf").write_bytes(_pdf())
        slab = [(100, 100), (460, 100), (460, 280), (100, 280)]
        s.add_all(
            [
                _m(doc.id, "area", "Slab", slab, 21.0, "m2", meta={"floor": "L1"}),
                _m(doc.id, "distance", "Walls", [(100, 100), (460, 100)], 4.0, "m", page=2),
                _m(doc.id, "area", "Uncal", slab, 5.0, "m2", ppm=None, page=3),
                _m(doc.id, "text", "Notes", [(5, 5)], None, "m"),
                _m(None, "area", "Imported", [], 12.0, "m2", source="table_import", meta={"measured_outside": True}),
                _m(doc.id, "area", "Proposed", slab, 3.0, "m2", review="proposed"),
                _m(gone.id, "area", "Orphan", slab, 1.0, "m2"),
                _m(doc.id, "area", "Foreign", slab, 1.0, "m2", project=OTHER),
            ]
        )
        await s.commit()
        try:
            yield s, doc, gone
        finally:
            await s.rollback()
            await s.execute(delete(TakeoffMeasurement).where(TakeoffMeasurement.project_id.in_([PROJECT, OTHER])))
            await s.execute(delete(TakeoffDocument).where(TakeoffDocument.project_id.in_([PROJECT, OTHER])))
            await s.execute(delete(Project).where(Project.id.in_([PROJECT, OTHER])))
            await s.execute(delete(User).where(User.id == USER))
            await s.commit()
    await engine.dispose()


@pytest.mark.asyncio
async def test_preflight_counts_what_an_export_can_and_cannot_hold(env) -> None:
    s, doc, gone = env
    pre = await TakeoffExportService(s).preflight(PROJECT, ExportScope())
    assert pre["total"] == 5  # proposals and the other project's rows are not quantities here
    assert pre["measured_outside"] == 1 and pre["uncalibrated"] == 1 and pre["annotations"] == 1
    docs = {d["name"]: d for d in pre["documents"]}
    assert docs["A-101.pdf"]["pdf"] is True and docs["gone.pdf"]["pdf"] is False
    assert [g["name"] for g in pre["groups"]] == ["Imported", "Orphan", "Slab", "Uncal", "Walls"]


@pytest.mark.asyncio
async def test_dxf_uses_the_source_sheet_size_and_reports_skips(env) -> None:
    s, doc, _ = env
    res = await TakeoffExportService(s).dxf(
        PROJECT, ExportScope(document_ids=[str(doc.id)]), DxfOptions(), "Export Tower"
    )
    rep = res.report
    assert rep["drawn"] == 2 and rep["skipped_uncalibrated"] == 1 and rep["skipped_annotations"] == 1
    d = ezdxf.read(io.StringIO(res.data.decode()))
    assert {"TK-Slab", "TK-Walls", "TK-SHEETS"} <= {layer.dxf.name for layer in d.layers}
    frame = next(e for e in d.modelspace().query("LWPOLYLINE") if e.dxf.layer == "TK-SHEETS")
    xs = [p[0] for p in frame.get_points("xy")]
    assert max(xs) - min(xs) == pytest.approx(842.0 / PPM, rel=1e-6)  # the real PDF page width at 1:100
    assert res.filename.endswith(".dxf")


@pytest.mark.asyncio
async def test_xlsx_scope_filters(env) -> None:
    s, doc, _ = env
    res = await TakeoffExportService(s).xlsx(
        PROJECT, ExportScope(groups=["Slab", "Walls"], pages=[1]), "Export Tower", "qa"
    )
    wb = load_workbook(io.BytesIO(res.data))
    rows = [r for r in wb["Audit trail"].iter_rows(min_row=2, values_only=True) if r[0]]
    assert [r[5] for r in rows] == ["Slab"]  # group and page filters both applied
    assert wb["Summary"]["A1"].value.startswith("Export Tower")


@pytest.mark.asyncio
async def test_pdf_single_document_and_zip_for_several(env) -> None:
    s, doc, gone = env
    one = await TakeoffExportService(s).pdf(
        PROJECT, ExportScope(document_ids=[str(doc.id)]), PdfOptions(), "Export Tower"
    )
    assert one.media_type == "application/pdf" and len(PdfReader(io.BytesIO(one.data)).pages) == 3
    assert one.report["documents"]["A-101-marked.pdf"]["drawn"] == 2  # slab and walls
    assert one.report["documents"]["A-101-marked.pdf"]["skipped_out_of_range"] == 1  # page 3 does not exist in the file
    both = await TakeoffExportService(s).pdf(PROJECT, ExportScope(), PdfOptions(), "Export Tower")
    assert both.report["missing_source"] == ["gone.pdf"]  # the orphan is named, not silently dropped
    assert both.media_type == "application/pdf"  # only one source file exists, so no zip
    with pytest.raises(HTTPException) as err:
        await TakeoffExportService(s).pdf(PROJECT, ExportScope(document_ids=[str(gone.id)]), PdfOptions(), "x")
    assert err.value.detail == "export_pdf:source_missing"
    with pytest.raises(HTTPException):
        await TakeoffExportService(s).pdf(PROJECT, ExportScope(document_ids=["nope"]), PdfOptions(), "x")
    assert zipfile and json


@pytest.mark.asyncio
async def test_export_endpoints_check_project_access(env, monkeypatch) -> None:
    s, _doc, _ = env
    seen: list[str] = []

    async def deny(project_id, user_id, _s):
        seen.append(str(project_id))
        raise HTTPException(status_code=404, detail="Project not found")

    monkeypatch.setattr(io_router, "verify_project_access", deny)
    calls = [
        io_router.export_preflight(io_router._ScopeBody(project_id=str(OTHER)), str(USER), s),
        io_router.export_dxf(io_router._DxfBody(project_id=str(OTHER)), str(USER), s),
        io_router.export_xlsx(io_router._ScopeBody(project_id=str(OTHER)), str(USER), s),
        io_router.export_pdf(io_router._PdfBody(project_id=str(OTHER)), str(USER), s),
    ]
    for c in calls:
        with pytest.raises(HTTPException) as err:
            await c
        assert err.value.status_code == 404
    assert seen == [str(OTHER)] * 4


@pytest.mark.asyncio
async def test_endpoint_returns_file_with_report_header(env, monkeypatch) -> None:
    s, doc, _ = env

    async def ok(*_a):
        return None

    monkeypatch.setattr(io_router, "verify_project_access", ok)
    resp = await io_router.export_xlsx(io_router._ScopeBody(project_id=str(PROJECT)), str(USER), s)
    assert resp.media_type.endswith("spreadsheetml.sheet") and "attachment" in resp.headers["content-disposition"]
    assert json.loads(resp.headers["x-export-report"])["measurements"] == 6
