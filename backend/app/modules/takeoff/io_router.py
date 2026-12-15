"""Takeoff import / export endpoints (mounted under the takeoff router).

Import: ``POST /import/preview/`` and ``/import/commit/`` take the same upload
and mapping, so preview and commit parse identical bytes; ``/import/batches/``
lists past imports and ``/import/batches/{id}/undo/`` removes one.
Export: ``POST /export/{dxf|xlsx|pdf}/``.
"""

from __future__ import annotations

import json
import logging
import uuid as _uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.content_disposition import attachment_disposition
from app.core.i18n import get_locale
from app.core.rate_limiter import upload_limiter
from app.core.validation.messages import translate
from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.takeoff import import_cache
from app.modules.takeoff.export_dxf import DxfOptions
from app.modules.takeoff.export_pdf import PdfOptions
from app.modules.takeoff.io_export_service import ExportScope, TakeoffExportService, report_header
from app.modules.takeoff.io_import_service import TakeoffImportService
from app.modules.takeoff.table_import import MAX_FILE_BYTES

logger = logging.getLogger(__name__)

io_router = APIRouter(tags=["takeoff"])


def _project_uuid(raw: str) -> _uuid.UUID:
    try:
        return _uuid.UUID(raw)
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=400, detail=translate("errors.takeoff_invalid_project_id", locale=get_locale())
        ) from exc


def _json_field(raw: str, name: str) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"{name} is not valid JSON") from exc
    if not isinstance(value, dict):
        raise HTTPException(status_code=422, detail=f"{name} must be a JSON object")
    return value


def _job_id(raw: str) -> str | None:
    if not raw:
        return None
    try:
        return str(_uuid.UUID(raw))
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail=translate("errors.takeoff_invalid_job_id", locale=get_locale())
        ) from exc


async def _read_upload(file: UploadFile) -> bytes:
    data = await file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="import_file:file_too_large")
    return data


@io_router.post(
    "/import/preview/",
    dependencies=[Depends(RequirePermission("takeoff.create"))],
)
async def import_preview(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: str = Form(...),
    mapping: str = Form(""),
    file: UploadFile = File(...),
) -> dict[str, Any]:
    """Read the file, suggest a column mapping and parse every row without writing anything."""
    pid = _project_uuid(project_id)
    await verify_project_access(pid, str(user_id), session)
    if not upload_limiter.is_allowed(str(user_id))[0]:
        raise HTTPException(
            status_code=429,
            detail=translate("errors.takeoff_too_many_uploads", locale=get_locale()),
            headers={"Retry-After": "60"},
        )
    data = await _read_upload(file)
    return await TakeoffImportService(session).preview(
        project_id=pid,
        filename=file.filename or "import.csv",
        data=data,
        mapping_raw=_json_field(mapping, "mapping") or None,
        user_id=str(user_id),
    )


@io_router.post(
    "/import/commit/",
    status_code=201,
    dependencies=[Depends(RequirePermission("takeoff.create"))],
)
async def import_commit(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: str = Form(...),
    mapping: str = Form(...),
    conditions: str = Form(""),
    digest: str = Form(...),
    document_id: str = Form(""),
    allow_duplicate: bool = Form(False),
    job_id: str = Form(""),
    file: UploadFile = File(...),
) -> dict[str, Any]:
    """Write the previewed rows. ``digest`` must match what preview returned for this file and mapping."""
    pid = _project_uuid(project_id)
    await verify_project_access(pid, str(user_id), session)
    data = await _read_upload(file)
    result = await TakeoffImportService(session).commit(
        project_id=pid,
        user_id=str(user_id),
        filename=file.filename or "import.csv",
        data=data,
        mapping_raw=_json_field(mapping, "mapping"),
        conditions_raw=_json_field(conditions, "conditions"),
        document_id=document_id or None,
        digest=digest,
        allow_duplicate=allow_duplicate,
        job_id=_job_id(job_id),
    )
    logger.info("takeoff import batch %s: %d rows into project %s", result["batch_id"], result["created"], pid)
    return result


@io_router.get("/import/progress/{job_id}/", dependencies=[Depends(RequirePermission("takeoff.create"))])
async def import_progress(job_id: str, user_id: CurrentUserId) -> dict[str, Any]:
    """How far a running commit got. Scoped to the caller: another user's job id reads as unknown."""
    found = import_cache.get_progress(str(user_id), _job_id(job_id) or "")
    return found or {"done": 0, "total": 0, "state": "unknown"}


@io_router.get(
    "/import/batches/",
    dependencies=[Depends(RequirePermission("takeoff.read"))],
)
async def import_batches(project_id: str, user_id: CurrentUserId, session: SessionDep) -> dict[str, Any]:
    pid = _project_uuid(project_id)
    await verify_project_access(pid, str(user_id), session)
    items = await TakeoffImportService(session).batches(pid)
    return {"items": items, "total": len(items)}


@io_router.delete(
    "/import/batches/{batch_id}/",
    dependencies=[Depends(RequirePermission("takeoff.delete"))],
)
async def import_undo(batch_id: str, project_id: str, user_id: CurrentUserId, session: SessionDep) -> dict[str, Any]:
    """Remove every measurement the batch created. The BOQ is untouched: an import only ever links."""
    pid = _project_uuid(project_id)
    await verify_project_access(pid, str(user_id), session)
    try:
        _uuid.UUID(batch_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail=translate("errors.takeoff_invalid_batch_id", locale=get_locale())
        ) from exc
    return await TakeoffImportService(session).undo(pid, batch_id)


# ── Export ───────────────────────────────────────────────────────────────


class _ScopeBody(BaseModel):
    project_id: str
    document_ids: list[str] | None = Field(default=None, max_length=500)
    groups: list[str] | None = Field(default=None, max_length=500)
    pages: list[int] | None = Field(default=None, max_length=5000)

    def scope(self) -> ExportScope:
        return ExportScope(self.document_ids, self.groups, self.pages)


class _DxfBody(_ScopeBody):
    unit: Literal["m", "mm", "cm", "ft", "in"] = "m"
    uncalibrated: Literal["skip", "paper"] = "skip"
    hatch: bool = True
    labels: bool = True
    sheet_frames: bool = True


class _PdfBody(_ScopeBody):
    labels: bool = True
    legend: bool = True
    summary_page: bool = True
    only_marked_pages: bool = False


async def _project_name(session: Any, pid: _uuid.UUID) -> str:
    from app.modules.projects.models import Project  # noqa: PLC0415

    return (await session.execute(select(Project.name).where(Project.id == pid))).scalar_one_or_none() or "project"


def _file_response(result: Any) -> Response:
    return Response(
        content=result.data,
        media_type=result.media_type,
        headers={
            "Content-Disposition": attachment_disposition(result.filename),
            "X-Export-Report": report_header(result.report),
            "Access-Control-Expose-Headers": "X-Export-Report, Content-Disposition",
        },
    )


@io_router.post("/export/preflight/", dependencies=[Depends(RequirePermission("takeoff.read"))])
async def export_preflight(body: _ScopeBody, user_id: CurrentUserId, session: SessionDep) -> dict[str, Any]:
    """What an export would contain and what it cannot: rows without geometry, uncalibrated sheets."""
    pid = _project_uuid(body.project_id)
    await verify_project_access(pid, str(user_id), session)
    return await TakeoffExportService(session).preflight(pid, body.scope())


@io_router.post("/export/dxf/", dependencies=[Depends(RequirePermission("takeoff.read"))])
async def export_dxf(body: _DxfBody, user_id: CurrentUserId, session: SessionDep) -> Response:
    pid = _project_uuid(body.project_id)
    await verify_project_access(pid, str(user_id), session)
    opts = DxfOptions(
        unit=body.unit,
        uncalibrated=body.uncalibrated,
        hatch=body.hatch,
        labels=body.labels,
        sheet_frames=body.sheet_frames,
    )
    result = await TakeoffExportService(session).dxf(pid, body.scope(), opts, await _project_name(session, pid))
    logger.info("takeoff dxf export by %s project %s: %s", user_id, pid, result.report)
    return _file_response(result)


@io_router.post("/export/xlsx/", dependencies=[Depends(RequirePermission("takeoff.read"))])
async def export_xlsx(body: _ScopeBody, user_id: CurrentUserId, session: SessionDep) -> Response:
    pid = _project_uuid(body.project_id)
    await verify_project_access(pid, str(user_id), session)
    result = await TakeoffExportService(session).xlsx(
        pid, body.scope(), await _project_name(session, pid), str(user_id)
    )
    logger.info("takeoff xlsx export by %s project %s: %s", user_id, pid, result.report)
    return _file_response(result)


@io_router.post("/export/pdf/", dependencies=[Depends(RequirePermission("takeoff.read"))])
async def export_pdf(body: _PdfBody, user_id: CurrentUserId, session: SessionDep) -> Response:
    pid = _project_uuid(body.project_id)
    await verify_project_access(pid, str(user_id), session)
    opts = PdfOptions(
        labels=body.labels, legend=body.legend, summary_page=body.summary_page, only_marked_pages=body.only_marked_pages
    )
    result = await TakeoffExportService(session).pdf(pid, body.scope(), opts, await _project_name(session, pid))
    logger.info("takeoff pdf export by %s project %s: %s", user_id, pid, result.report)
    return _file_response(result)
