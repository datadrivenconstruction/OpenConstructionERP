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
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from app.core.rate_limiter import upload_limiter
from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.takeoff.io_import_service import TakeoffImportService
from app.modules.takeoff.table_import import MAX_FILE_BYTES

logger = logging.getLogger(__name__)

io_router = APIRouter(tags=["takeoff"])


def _project_uuid(raw: str) -> _uuid.UUID:
    try:
        return _uuid.UUID(raw)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid project_id (must be a UUID)") from exc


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
            detail="Too many uploads. Please wait a moment and try again.",
            headers={"Retry-After": "60"},
        )
    data = await _read_upload(file)
    return await TakeoffImportService(session).preview(
        project_id=pid,
        filename=file.filename or "import.csv",
        data=data,
        mapping_raw=_json_field(mapping, "mapping") or None,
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
    )
    logger.info("takeoff import batch %s: %d rows into project %s", result["batch_id"], result["created"], pid)
    return result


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
        raise HTTPException(status_code=400, detail="Invalid batch id") from exc
    return await TakeoffImportService(session).undo(pid, batch_id)
