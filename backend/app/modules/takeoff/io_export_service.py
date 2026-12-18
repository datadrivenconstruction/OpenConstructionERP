"""Load a project's confirmed measurements and render them as DXF, XLSX or marked-up PDF.

Reads only confirmed rows (a proposal is not a quantity), applies the caller's
scope (documents, conditions, pages) and runs the CPU-heavy rendering in a
worker thread so a large sheet never blocks the event loop.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.register_context import load_project_country
from app.core.storage import is_within_safe_root
from app.modules.takeoff.export_dxf import DxfOptions, build_dxf
from app.modules.takeoff.export_model import ExportMeasurement
from app.modules.takeoff.export_pdf import PdfOptions, build_marked_pdf, page_sizes
from app.modules.takeoff.export_xlsx import build_workbook
from app.modules.takeoff.models import TakeoffDocument, TakeoffMeasurement
from app.modules.takeoff.repository import MeasurementRepository
from app.modules.takeoff.service import _find_existing_takeoff_pdf

logger = logging.getLogger(__name__)

MAX_PDF_BYTES = 300 * 1024 * 1024


@dataclass
class ExportScope:
    document_ids: list[str] | None = None
    groups: list[str] | None = None
    pages: list[int] | None = None


@dataclass
class ExportResult:
    data: bytes
    filename: str
    media_type: str
    report: dict[str, Any] = field(default_factory=dict)


def _to_export(m: TakeoffMeasurement, names: dict[str, str]) -> ExportMeasurement:
    pts = [(float(p.get("x", 0.0)), float(p.get("y", 0.0))) for p in (m.points or []) if isinstance(p, dict)]
    return ExportMeasurement(
        id=str(m.id),
        document_id=m.document_id,
        document_name=names.get(m.document_id or "", m.drawing_title or (m.document_id or "")),
        page=m.page,
        type=m.type,
        group_name=m.group_name,
        group_color=m.group_color,
        annotation=m.annotation or "",
        points=pts,
        measurement_value=float(m.measurement_value) if m.measurement_value is not None else None,
        measurement_unit=m.measurement_unit or "m",
        depth=float(m.depth) if m.depth is not None else None,
        volume=float(m.volume) if m.volume is not None else None,
        perimeter=float(m.perimeter) if m.perimeter is not None else None,
        count_value=m.count_value,
        is_deduction=bool(m.is_deduction),
        scale_pixels_per_unit=m.scale_pixels_per_unit,
        scale_source=m.scale_source,
        source=m.source or "manual",
        review_status=m.review_status or "confirmed",
        confidence=m.confidence,
        created_by=m.created_by or "",
        created_at=m.created_at.isoformat() if m.created_at else "",
        drawing_number=m.drawing_number,
        drawing_title=m.drawing_title,
        drawing_revision=m.drawing_revision,
        linked_boq_position_id=m.linked_boq_position_id,
        metadata_=dict(m.metadata_) if isinstance(m.metadata_, dict) else {},
    )


class TakeoffExportService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = MeasurementRepository(session)

    async def _documents(self, project_id: uuid.UUID) -> dict[str, TakeoffDocument]:
        rows = (
            (await self.session.execute(select(TakeoffDocument).where(TakeoffDocument.project_id == project_id)))
            .scalars()
            .all()
        )
        return {str(d.id): d for d in rows}

    async def load(
        self, project_id: uuid.UUID, scope: ExportScope
    ) -> tuple[list[ExportMeasurement], dict[str, TakeoffDocument]]:
        docs = await self._documents(project_id)
        names = {k: d.filename for k, d in docs.items()}
        rows = await self.repo.all_for_project(project_id)
        out = []
        for m in rows:
            if scope.document_ids is not None and (m.document_id or "") not in scope.document_ids:
                continue
            if scope.groups is not None and m.group_name not in scope.groups:
                continue
            if scope.pages is not None and m.page not in scope.pages:
                continue
            out.append(_to_export(m, names))
        out.sort(key=lambda e: (e.document_name.lower(), e.page, e.group_name.lower(), e.id))
        return out, docs

    @staticmethod
    def _pdf_path(doc: TakeoffDocument | None) -> Path | None:
        if doc is None:
            return None
        path = _find_existing_takeoff_pdf(str(doc.id))
        if path is None and doc.file_path:
            try:
                cand = Path(doc.file_path).resolve()
            except OSError:
                cand = None
            if cand is not None and cand.is_file():
                path = cand
        if path is None or path.is_symlink() or not path.is_file() or not is_within_safe_root(path):
            return None
        return path

    async def preflight(self, project_id: uuid.UUID, scope: ExportScope) -> dict[str, Any]:
        ms, docs = await self.load(project_id, scope)
        real = [m for m in ms if not m.is_annotation]
        drawable = [m for m in real if m.points]
        sheet_scale: dict[tuple[str | None, int], bool] = {}
        for m in drawable:
            sheet_scale[(m.document_id, m.page)] = sheet_scale.get((m.document_id, m.page), False) or bool(
                m.scale_pixels_per_unit
            )
        uncal = sum(1 for m in drawable if not sheet_scale[(m.document_id, m.page)])
        groups: dict[str, dict[str, Any]] = {}
        for m in real:
            g = groups.setdefault(m.group_name, {"name": m.group_name, "color": m.color, "rows": 0})
            g["rows"] += 1
        per_doc: dict[str, dict[str, Any]] = {}
        for m in real:
            key = m.document_id or ""
            d = per_doc.setdefault(
                key, {"id": key, "name": m.document_name or "(no document)", "rows": 0, "pages": set(), "pdf": False}
            )
            d["rows"] += 1
            d["pages"].add(m.page)
        for key, d in per_doc.items():
            d["pdf"] = self._pdf_path(docs.get(key)) is not None
            d["pages"] = sorted(d["pages"])
        return {
            "total": len(real),
            "drawable": len(drawable),
            "measured_outside": sum(1 for m in real if not m.points),
            "uncalibrated": uncal,
            "annotations": len(ms) - len(real),
            "deductions": sum(1 for m in real if m.is_deduction),
            "groups": sorted(groups.values(), key=lambda g: g["name"].lower()),
            "documents": sorted(per_doc.values(), key=lambda d: d["name"].lower()),
        }

    async def dxf(
        self, project_id: uuid.UUID, scope: ExportScope, options: DxfOptions, project_name: str
    ) -> ExportResult:
        ms, docs = await self.load(project_id, scope)
        sizes: dict[tuple[str | None, int], tuple[float, float]] = {}
        for key in {m.document_id for m in ms if m.points}:
            path = self._pdf_path(docs.get(key or ""))
            if path is not None:
                try:
                    data = await asyncio.to_thread(path.read_bytes)
                    for page, size in (await asyncio.to_thread(page_sizes, data)).items():
                        sizes[(key, page)] = size
                except Exception:  # an unreadable source only costs the sheet frame size
                    logger.warning("takeoff dxf export: cannot read page sizes of %s", key, exc_info=True)
        data, report = await asyncio.to_thread(build_dxf, ms, options, sizes)
        return ExportResult(data, f"{_stem(project_name)}-takeoff.dxf", "application/dxf", report.as_dict())

    async def xlsx(self, project_id: uuid.UUID, scope: ExportScope, project_name: str, user_label: str) -> ExportResult:
        ms, _docs = await self.load(project_id, scope)
        boq = await self._boq_positions({m.linked_boq_position_id for m in ms if m.linked_boq_position_id})
        scope_text = "all sheets" if scope.document_ids is None else f"{len(scope.document_ids)} document(s)"
        if scope.groups is not None:
            scope_text += f", {len(scope.groups)} condition(s)"
        data = await asyncio.to_thread(
            build_workbook,
            ms,
            project_name=project_name,
            scope=scope_text,
            generated_by=user_label,
            boq_positions=boq,
            country=await load_project_country(self.session, project_id),
        )
        return ExportResult(
            data,
            f"{_stem(project_name)}-takeoff.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            {"measurements": len(ms)},
        )

    async def _boq_positions(self, ids: set[str | None]) -> dict[str, dict[str, str]]:
        clean: list[uuid.UUID] = []
        for i in ids:
            try:
                clean.append(uuid.UUID(str(i)))
            except (ValueError, TypeError):
                continue
        if not clean:
            return {}
        from app.modules.boq.models import Position  # noqa: PLC0415 - avoid import cycle

        rows = (
            await self.session.execute(
                select(Position.id, Position.ordinal, Position.description, Position.unit).where(Position.id.in_(clean))
            )
        ).all()
        return {str(r[0]): {"ordinal": r[1] or "", "description": r[2] or "", "unit": r[3] or ""} for r in rows}

    async def pdf(
        self, project_id: uuid.UUID, scope: ExportScope, options: PdfOptions, project_name: str
    ) -> ExportResult:
        ms, docs = await self.load(project_id, scope)
        by_doc: dict[str, list[ExportMeasurement]] = {}
        for m in ms:
            if m.document_id and m.document_id in docs:
                by_doc.setdefault(m.document_id, []).append(m)
        if not by_doc:
            raise HTTPException(status_code=422, detail="export_pdf:no_pdf_documents")
        outputs: list[tuple[str, bytes, dict[str, Any]]] = []
        missing: list[str] = []
        for doc_id, rows in by_doc.items():
            path = self._pdf_path(docs[doc_id])
            if path is None:
                missing.append(docs[doc_id].filename)
                continue
            if path.stat().st_size > MAX_PDF_BYTES:
                raise HTTPException(status_code=413, detail="export_pdf:file_too_large")
            src = await asyncio.to_thread(path.read_bytes)
            title = docs[doc_id].filename.rsplit(".", 1)[0]
            try:
                data, rep = await asyncio.to_thread(build_marked_pdf, src, rows, options, title=title)
            except Exception as exc:
                logger.warning("takeoff pdf export failed for %s", doc_id, exc_info=True)
                raise HTTPException(status_code=422, detail="export_pdf:unreadable_source") from exc
            outputs.append((f"{title}-marked.pdf", data, rep.as_dict()))
        if not outputs:
            raise HTTPException(status_code=422, detail="export_pdf:source_missing")
        report = {"documents": {n: r for n, _d, r in outputs}, "missing_source": missing}
        if len(outputs) == 1:
            name, data, _ = outputs[0]
            return ExportResult(data, name, "application/pdf", report)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
            used: set[str] = set()
            for name, data, _ in outputs:
                n, i = name, 1
                while n in used:
                    i += 1
                    n = f"{name[:-4]}-{i}.pdf"
                used.add(n)
                zf.writestr(n, data)
        return ExportResult(buf.getvalue(), f"{_stem(project_name)}-marked-pdf-set.zip", "application/zip", report)


def _stem(name: str) -> str:
    keep = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in (name or "project")).strip()
    return keep[:60] or "project"


def report_header(report: dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=True, separators=(",", ":"))[:4000]
