# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Document tables API routes.

Route prefix (mounted by the module loader): ``/api/v1/document-tables``.

Endpoints:
    POST   /documents/{document_id}/extract/   - find the tables of a PDF, XLSX or CSV document
    POST   /bim-schedules/                     - element quantities of a model, one table per category
    GET    /sets/                              - table sets of a project (optionally of one source)
    GET    /sets/{id}                          - one table set with its tables
    POST   /sets/{id}/export/                  - store the selected tables as the schedule document
    GET    /sets/{id}/workbook.xlsx            - download a fresh workbook of the current tables
    POST   /sets/{id}/diff/                    - diff an edited workbook (stores nothing)
    POST   /sets/{id}/versions/                - store a confirmed workbook as the next schedule version
    GET    /sets/{id}/validation/              - rule set ``document_tables`` over the current tables
    POST   /sets/{id}/push/                    - map the rows of one table into a BOQ or requirement set
    GET    /mappings/                          - saved column mappings of a project
    POST   /mappings/                          - save (or overwrite) a column mapping
    DELETE /mappings/{id}                      - delete a saved mapping

Every handler resolves the project from the stored row (or the request body)
and calls ``verify_project_access`` before reading or writing.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response

from app.core.i18n import get_locale
from app.dependencies import CurrentUserId, CurrentUserPayload, RequirePermission, SessionDep, verify_project_access
from app.modules.document_tables.models import DocumentTableSet
from app.modules.document_tables.schemas import (
    BimScheduleRequest,
    DiffResponse,
    ExportRequest,
    ExportResponse,
    ExtractRequest,
    MappingTemplateCreate,
    MappingTemplateListResponse,
    MappingTemplateResponse,
    PushRequest,
    PushResponse,
    TableSetListResponse,
    TableSetResponse,
    TableSetSummary,
    VersionResponse,
)
from app.modules.document_tables.service import MAX_UPLOAD_BYTES, DocumentTablesService

router = APIRouter(tags=["document-tables"])

_READ = Depends(RequirePermission("document_tables.read"))
_CREATE = Depends(RequirePermission("document_tables.create"))
_DELETE = Depends(RequirePermission("document_tables.delete"))
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _service(session: SessionDep) -> DocumentTablesService:
    return DocumentTablesService(session)


def _summary(row: DocumentTableSet) -> TableSetSummary:
    return TableSetSummary(
        id=row.id,
        source_kind=row.source_kind,
        source_id=row.source_id,
        source_name=row.source_name,
        source_format=row.source_format,
        source_version=row.source_version,
        status=row.status,
        table_count=len(row.tables or []),
        schedule_document_id=row.schedule_document_id,
        schedule_version=row.schedule_version,
        created_at=row.created_at,
    )


async def _read_upload(file: UploadFile) -> bytes:
    from app.core.upload_streaming import stream_upload_to_temp

    try:
        async with stream_upload_to_temp(file, max_bytes=MAX_UPLOAD_BYTES) as staged:
            return staged.path.read_bytes()
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Workbook too large (max {MAX_UPLOAD_BYTES // (1024 * 1024)} MB).",
        ) from exc


async def _owned_set(
    set_id: uuid.UUID, user_id: str, session: SessionDep, svc: DocumentTablesService
) -> DocumentTableSet:
    row = await svc.get(set_id)
    await verify_project_access(row.project_id, user_id, session)
    return row


def _decimal_hint(requested: str | None) -> str | None:
    if requested:
        return requested
    from app.modules.quote_capture.numbers import decimal_mark

    return decimal_mark(get_locale())


# ── Extract ─────────────────────────────────────────────────────────────


@router.post(
    "/documents/{document_id}/extract/", response_model=TableSetResponse, status_code=201, dependencies=[_CREATE]
)
async def extract_document_tables(
    document_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    body: ExtractRequest | None = None,
    svc: DocumentTablesService = Depends(_service),
) -> TableSetResponse:
    """Find the tables of a stored document and keep them as a table set."""
    from app.modules.documents.models import Document

    doc = await session.get(Document, document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    await verify_project_access(doc.project_id, user_id, session)
    row = await svc.extract_document(
        document_id, user_id=user_id, decimal_hint=_decimal_hint(body.decimal_mark if body else None)
    )
    return TableSetResponse.model_validate(row)


@router.post("/bim-schedules/", response_model=TableSetResponse, status_code=201, dependencies=[_CREATE])
async def build_bim_schedule(
    body: BimScheduleRequest,
    session: SessionDep,
    user_id: CurrentUserId,
    svc: DocumentTablesService = Depends(_service),
) -> TableSetResponse:
    """Element quantities of one model, one table per category."""
    await verify_project_access(body.project_id, user_id, session)
    row = await svc.build_bim_schedule(body.project_id, body.model_id, user_id=user_id, categories=body.categories)
    return TableSetResponse.model_validate(row)


# ── Sets ────────────────────────────────────────────────────────────────


@router.get("/sets/", response_model=TableSetListResponse, dependencies=[_READ])
async def list_sets(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    source_id: str | None = Query(default=None, max_length=64),
    schedule_document_id: uuid.UUID | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=500),
    svc: DocumentTablesService = Depends(_service),
) -> TableSetListResponse:
    await verify_project_access(project_id, user_id, session)
    rows = await svc.list(project_id, source_id=source_id, schedule_document_id=schedule_document_id)
    return TableSetListResponse(
        items=[_summary(r) for r in rows[offset : offset + limit]], total=len(rows), offset=offset, limit=limit
    )


@router.get("/sets/{set_id}", response_model=TableSetResponse, dependencies=[_READ])
async def get_set(
    set_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId, svc: DocumentTablesService = Depends(_service)
) -> TableSetResponse:
    return TableSetResponse.model_validate(await _owned_set(set_id, user_id, session, svc))


@router.post("/sets/{set_id}/export/", response_model=ExportResponse, dependencies=[_CREATE])
async def export_set(
    set_id: uuid.UUID,
    body: ExportRequest,
    session: SessionDep,
    user_id: CurrentUserId,
    svc: DocumentTablesService = Depends(_service),
) -> ExportResponse:
    """Store the selected tables as the schedule document and link it to the source."""
    await _owned_set(set_id, user_id, session, svc)
    row = await svc.export(set_id, body.table_indices, user_id=user_id)
    assert row.schedule_document_id is not None  # noqa: S101 - set by export
    return ExportResponse(
        set=TableSetResponse.model_validate(row),
        schedule_document_id=row.schedule_document_id,
        schedule_version=row.schedule_version,
        file_name=svc.schedule_file_name(row),
    )


@router.get("/sets/{set_id}/workbook.xlsx", dependencies=[_READ])
async def download_workbook(
    set_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId, svc: DocumentTablesService = Depends(_service)
) -> Response:
    row = await _owned_set(set_id, user_id, session, svc)
    content = svc.workbook_bytes(row)
    name = svc.schedule_file_name(row)
    return Response(
        content=content, media_type=_XLSX, headers={"Content-Disposition": f'attachment; filename="{name}"'}
    )


@router.post("/sets/{set_id}/diff/", response_model=DiffResponse, dependencies=[_READ])
async def diff_workbook(
    set_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    file: UploadFile = File(...),
    svc: DocumentTablesService = Depends(_service),
) -> DiffResponse:
    """Show what an edited workbook changes; nothing is stored."""
    await _owned_set(set_id, user_id, session, svc)
    return DiffResponse.model_validate(await svc.diff_upload(set_id, await _read_upload(file)))


@router.post("/sets/{set_id}/versions/", response_model=VersionResponse, status_code=201, dependencies=[_CREATE])
async def create_version(
    set_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    file: UploadFile = File(...),
    notes: str | None = Form(default=None, max_length=2000),
    svc: DocumentTablesService = Depends(_service),
) -> VersionResponse:
    """Store a confirmed workbook as the next version of the schedule document."""
    await _owned_set(set_id, user_id, session, svc)
    row, totals = await svc.create_version(set_id, await _read_upload(file), user_id=user_id, notes=notes)
    assert row.schedule_document_id is not None  # noqa: S101 - create_version requires it
    return VersionResponse(
        set=TableSetResponse.model_validate(row),
        schedule_document_id=row.schedule_document_id,
        schedule_version=row.schedule_version,
        totals=totals,
    )


@router.get("/sets/{set_id}/validation/", dependencies=[_READ])
async def validate_set(
    set_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId, svc: DocumentTablesService = Depends(_service)
) -> dict:
    row = await _owned_set(set_id, user_id, session, svc)
    return await svc.validate(row.current_tables or row.tables or [], locale=get_locale())


@router.post("/sets/{set_id}/push/", response_model=PushResponse, dependencies=[_CREATE])
async def push_rows(
    set_id: uuid.UUID,
    body: PushRequest,
    session: SessionDep,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    svc: DocumentTablesService = Depends(_service),
) -> PushResponse:
    """Map the rows of one table into a BOQ or a requirement set."""
    await _owned_set(set_id, user_id, session, svc)
    # The rows land in another module: the caller needs that module's write permission too.
    await RequirePermission(_TARGET_PERMISSION[body.target])(payload)
    result = await svc.push(
        set_id,
        table_index=body.table_index,
        target=body.target,
        target_id=body.target_id,
        column_map=body.column_map,
        user_id=user_id,
        template_id=body.template_id,
        save_template_as=body.save_template_as,
        row_ids=body.row_ids,
    )
    return PushResponse.model_validate(result)


_TARGET_PERMISSION = {
    "boq": "boq.create",
    "requirements": "requirements.create",
    "procurement": "procurement.create",
}


# ── Mapping templates ───────────────────────────────────────────────────


@router.get("/mappings/", response_model=MappingTemplateListResponse, dependencies=[_READ])
async def list_mappings(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    target: str | None = Query(default=None, pattern=r"^(boq|requirements|procurement)$"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=500),
    svc: DocumentTablesService = Depends(_service),
) -> MappingTemplateListResponse:
    await verify_project_access(project_id, user_id, session)
    rows = await svc.list_templates(project_id, target)
    return MappingTemplateListResponse(
        items=[MappingTemplateResponse.model_validate(r) for r in rows[offset : offset + limit]],
        total=len(rows),
        offset=offset,
        limit=limit,
    )


@router.post("/mappings/", response_model=MappingTemplateResponse, status_code=201, dependencies=[_CREATE])
async def save_mapping(
    body: MappingTemplateCreate,
    session: SessionDep,
    user_id: CurrentUserId,
    svc: DocumentTablesService = Depends(_service),
) -> MappingTemplateResponse:
    await verify_project_access(body.project_id, user_id, session)
    row = await svc.save_template(body.project_id, body.name, body.target, body.column_map, user_id=user_id)
    return MappingTemplateResponse.model_validate(row)


@router.delete("/mappings/{template_id}", status_code=204, dependencies=[_DELETE])
async def delete_mapping(
    template_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId, svc: DocumentTablesService = Depends(_service)
) -> Response:
    row = await svc.get_template(template_id)
    await verify_project_access(row.project_id, user_id, session)
    await svc.delete_template(template_id)
    return Response(status_code=204)
