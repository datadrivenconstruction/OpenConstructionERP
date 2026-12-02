# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Norms registry API, mounted at /api/v1/norms-registry."""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import ValidationError

from app.dependencies import (
    CurrentUserId,
    CurrentUserPayload,
    RequirePermission,
    SessionDep,
    accessible_project_ids,
    verify_project_access,
)
from app.modules.norms_registry.extract import ExtractError
from app.modules.norms_registry.schemas import (
    ApplicabilityIn,
    ApplicabilityOut,
    ClauseIn,
    ClauseNode,
    ClauseOut,
    DocumentIn,
    DocumentOut,
    DocumentUpdate,
    DraftListResponse,
    DraftOut,
    DraftReview,
    ImportResult,
    LinkIn,
    LinkListResponse,
    LinkOut,
    PackIn,
    PresetOut,
    SearchResponse,
    StatsOut,
    ValidationOut,
)
from app.modules.norms_registry.service import NormsError, NormsRegistryService

router = APIRouter(tags=["norms_registry"])

MAX_UPLOAD_BYTES = 50 * 1024 * 1024


def _tenant(payload: dict[str, Any]) -> str | None:
    # Only an explicit tenant claim scopes rows; single-tenant installs share the registry.
    tenant = payload.get("tenant_id")
    return str(tenant) if tenant else None


def _service(session: SessionDep, payload: CurrentUserPayload) -> NormsRegistryService:
    return NormsRegistryService(session, _tenant(payload))


def _fail(exc: NormsError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.code)


def _read_perm() -> Any:
    return Depends(RequirePermission("norms_registry.read"))


async def _read_upload(file: UploadFile) -> bytes:
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="file_too_large")
    return data


def _document_form(raw: str) -> DocumentIn:
    try:
        return DocumentIn.model_validate(json.loads(raw or "{}"))
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail="invalid_document_metadata") from exc


@router.get("/stats", response_model=StatsOut)
async def stats(_perm: None = _read_perm(), svc: NormsRegistryService = Depends(_service)) -> StatsOut:
    return await svc.stats()


# ── presets ────────────────────────────────────────────────────────────────


@router.get("/presets", response_model=list[PresetOut])
async def list_presets(_perm: None = _read_perm(), svc: NormsRegistryService = Depends(_service)) -> list[PresetOut]:
    return await svc.list_presets()


@router.post("/presets/{key}/install", response_model=ImportResult)
async def install_preset(
    key: str,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("norms_registry.manage")),
    svc: NormsRegistryService = Depends(_service),
) -> ImportResult:
    try:
        return await svc.install_preset(key, user_id)
    except NormsError as exc:
        raise _fail(exc) from exc


# ── documents and clauses ──────────────────────────────────────────────────


@router.get("/documents", response_model=dict)
async def list_documents(
    country: str | None = Query(default=None, max_length=200),
    status: str | None = Query(default=None, max_length=20),
    discipline: str | None = Query(default=None, max_length=60),
    q: str | None = Query(default=None, max_length=200),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=1000),
    _perm: None = _read_perm(),
    svc: NormsRegistryService = Depends(_service),
) -> dict[str, Any]:
    items, total = await svc.list_documents(
        country=country, status=status, discipline=discipline, q=q, limit=limit, offset=offset
    )
    return {"items": [i.model_dump(mode="json") for i in items], "total": total, "offset": offset, "limit": limit}


@router.post("/documents", response_model=DocumentOut, status_code=201)
async def create_document(
    data: DocumentIn,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("norms_registry.create")),
    svc: NormsRegistryService = Depends(_service),
) -> DocumentOut:
    try:
        return await svc.document_out(await svc.create_document(data, user_id))
    except NormsError as exc:
        raise _fail(exc) from exc


@router.get("/documents/{document_id}", response_model=DocumentOut)
async def get_document(
    document_id: uuid.UUID, _perm: None = _read_perm(), svc: NormsRegistryService = Depends(_service)
) -> DocumentOut:
    try:
        return await svc.document_out(await svc.get_document(document_id))
    except NormsError as exc:
        raise _fail(exc) from exc


@router.patch("/documents/{document_id}", response_model=DocumentOut)
async def update_document(
    document_id: uuid.UUID,
    data: DocumentUpdate,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("norms_registry.update")),
    svc: NormsRegistryService = Depends(_service),
) -> DocumentOut:
    try:
        return await svc.document_out(await svc.update_document(document_id, data, user_id))
    except NormsError as exc:
        raise _fail(exc) from exc


@router.delete("/documents/{document_id}", status_code=204)
async def delete_document(
    document_id: uuid.UUID,
    _perm: None = Depends(RequirePermission("norms_registry.delete")),
    svc: NormsRegistryService = Depends(_service),
) -> None:
    try:
        await svc.delete_document(document_id)
    except NormsError as exc:
        raise _fail(exc) from exc


@router.get("/documents/{document_id}/clauses", response_model=list[ClauseNode])
async def clause_tree(
    document_id: uuid.UUID, _perm: None = _read_perm(), svc: NormsRegistryService = Depends(_service)
) -> list[ClauseNode]:
    try:
        return await svc.clause_tree(document_id)
    except NormsError as exc:
        raise _fail(exc) from exc


@router.post("/documents/{document_id}/clauses", response_model=ClauseOut, status_code=201)
async def add_clause(
    document_id: uuid.UUID,
    data: ClauseIn,
    _perm: None = Depends(RequirePermission("norms_registry.update")),
    svc: NormsRegistryService = Depends(_service),
) -> ClauseOut:
    try:
        clause = await svc.add_clause(document_id, data)
        return svc.clause_out(clause, await svc.get_document(document_id))
    except NormsError as exc:
        raise _fail(exc) from exc


@router.get("/clauses/{clause_id}", response_model=ClauseOut)
async def get_clause(
    clause_id: uuid.UUID, _perm: None = _read_perm(), svc: NormsRegistryService = Depends(_service)
) -> ClauseOut:
    try:
        return svc.clause_out(*await svc.get_clause(clause_id))
    except NormsError as exc:
        raise _fail(exc) from exc


@router.get("/clauses/{clause_id}/cite", response_model=dict)
async def cite_clause(
    clause_id: uuid.UUID, _perm: None = _read_perm(), svc: NormsRegistryService = Depends(_service)
) -> dict[str, str]:
    try:
        return {"citation": await svc.cite(clause_id)}
    except NormsError as exc:
        raise _fail(exc) from exc


# ── search ─────────────────────────────────────────────────────────────────


@router.get("/search", response_model=SearchResponse)
async def search(
    session: SessionDep,
    user_id: CurrentUserId,
    q: str = Query(..., min_length=1, max_length=300),
    country: str | None = Query(default=None, max_length=200),
    discipline: str | None = Query(default=None, max_length=60),
    current_only: bool = Query(default=False),
    language: str | None = Query(default=None, max_length=8),
    project_id: uuid.UUID | None = Query(default=None),
    k: int = Query(default=20, ge=1, le=100),
    _perm: None = _read_perm(),
    svc: NormsRegistryService = Depends(_service),
) -> SearchResponse:
    ids = None
    if project_id is not None:
        await verify_project_access(project_id, user_id, session)
        ids = await svc.applicable_document_ids(project_id)
    return await svc.search(
        q,
        country=country,
        discipline=discipline,
        current_only=current_only,
        language=language,
        document_ids=ids,
        k=k,
    )


# ── import ─────────────────────────────────────────────────────────────────


@router.post("/import/pack", response_model=ImportResult)
async def import_pack(
    pack: PackIn,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("norms_registry.import")),
    svc: NormsRegistryService = Depends(_service),
) -> ImportResult:
    return await svc.import_pack(pack, user_id)


@router.post("/import/pack-file", response_model=ImportResult)
async def import_pack_file(
    user_id: CurrentUserId,
    file: UploadFile = File(...),
    document: str = Form(default=""),
    _perm: None = Depends(RequirePermission("norms_registry.import")),
    svc: NormsRegistryService = Depends(_service),
) -> ImportResult:
    """A ``.json`` pack, or a ``.csv`` of clauses with the document metadata in ``document``."""
    content = await _read_upload(file)
    name = (file.filename or "").lower()
    try:
        if name.endswith(".csv"):
            pack = svc.pack_from_csv(content, _document_form(document))
        else:
            pack = PackIn.model_validate(json.loads(content.decode("utf-8-sig")))
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail="invalid_pack") from exc
    return await svc.import_pack(pack, user_id)


@router.post("/import/file", response_model=DraftOut, status_code=201)
async def import_file(
    user_id: CurrentUserId,
    file: UploadFile = File(...),
    document: str = Form(...),
    _perm: None = Depends(RequirePermission("norms_registry.import")),
    svc: NormsRegistryService = Depends(_service),
) -> DraftOut:
    """Split a PDF/DOCX into a draft for review; nothing is stored as norms yet."""
    meta = _document_form(document)
    content = await _read_upload(file)
    try:
        draft = await svc.create_draft_from_file(content, file.filename or "upload", meta, user_id)
    except ExtractError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return DraftOut.model_validate(draft)


@router.get("/drafts", response_model=DraftListResponse)
async def list_drafts(
    status: str | None = Query(default=None, max_length=20),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=200),
    _perm: None = _read_perm(),
    svc: NormsRegistryService = Depends(_service),
) -> DraftListResponse:
    drafts = await svc.list_drafts(status)
    return DraftListResponse(
        items=[DraftOut.model_validate(d) for d in drafts[offset : offset + limit]],
        total=len(drafts),
        offset=offset,
        limit=limit,
    )


@router.get("/drafts/{draft_id}", response_model=DraftOut)
async def get_draft(
    draft_id: uuid.UUID, _perm: None = _read_perm(), svc: NormsRegistryService = Depends(_service)
) -> DraftOut:
    try:
        return DraftOut.model_validate(await svc.get_draft(draft_id))
    except NormsError as exc:
        raise _fail(exc) from exc


@router.post("/drafts/{draft_id}/review", response_model=DraftOut)
async def review_draft(
    draft_id: uuid.UUID,
    review: DraftReview,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("norms_registry.approve_import")),
    svc: NormsRegistryService = Depends(_service),
) -> DraftOut:
    try:
        return DraftOut.model_validate(await svc.review_draft(draft_id, review, user_id))
    except NormsError as exc:
        raise _fail(exc) from exc


# ── project applicability and validation ───────────────────────────────────


@router.get("/projects/{project_id}/applicability", response_model=ApplicabilityOut)
async def get_applicability(
    project_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = _read_perm(),
    svc: NormsRegistryService = Depends(_service),
) -> ApplicabilityOut:
    await verify_project_access(project_id, user_id, session)
    return await svc.get_applicability(project_id)


@router.put("/projects/{project_id}/applicability", response_model=ApplicabilityOut)
async def set_applicability(
    project_id: uuid.UUID,
    data: ApplicabilityIn,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("norms_registry.update")),
    svc: NormsRegistryService = Depends(_service),
) -> ApplicabilityOut:
    await verify_project_access(project_id, user_id, session)
    try:
        return await svc.set_applicability(project_id, data, user_id)
    except NormsError as exc:
        raise _fail(exc) from exc


@router.get("/projects/{project_id}/validation", response_model=ValidationOut)
async def validate_project(
    project_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = _read_perm(),
    svc: NormsRegistryService = Depends(_service),
) -> ValidationOut:
    await verify_project_access(project_id, user_id, session)
    return await svc.validate_project(project_id)


# ── clause links ───────────────────────────────────────────────────────────


@router.get("/links", response_model=LinkListResponse)
async def list_links(
    session: SessionDep,
    user_id: CurrentUserId,
    target_kind: str | None = Query(default=None, max_length=64),
    target_id: uuid.UUID | None = Query(default=None),
    project_id: uuid.UUID | None = Query(default=None),
    clause_id: uuid.UUID | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=500),
    _perm: None = _read_perm(),
    svc: NormsRegistryService = Depends(_service),
) -> LinkListResponse:
    if project_id is not None:
        await verify_project_access(project_id, user_id, session)
    allowed = await accessible_project_ids(session, user_id)
    links = await svc.list_links(
        target_kind=target_kind,
        target_id=target_id,
        project_id=project_id,
        clause_id=clause_id,
        project_ids=allowed,
    )
    return LinkListResponse(items=links[offset : offset + limit], total=len(links), offset=offset, limit=limit)


@router.post("/links", response_model=LinkOut, status_code=201)
async def create_link(
    data: LinkIn,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("norms_registry.link")),
    svc: NormsRegistryService = Depends(_service),
) -> LinkOut:
    if data.project_id is not None:
        await verify_project_access(data.project_id, user_id, session)
    try:
        return await svc.create_link(data, user_id)
    except NormsError as exc:
        raise _fail(exc) from exc


@router.delete("/links/{link_id}", status_code=204)
async def delete_link(
    link_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("norms_registry.link")),
    svc: NormsRegistryService = Depends(_service),
) -> None:
    try:
        link = await svc.get_link(link_id)
        if link.project_id is not None:
            await verify_project_access(link.project_id, user_id, session)
        await svc.delete_link(link_id, user_id)
    except NormsError as exc:
        raise _fail(exc) from exc
