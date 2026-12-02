# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue anchor API routes.

Route prefix (mounted by the module loader): ``/api/v1/issue-anchors``.

Endpoints:
    POST   /projects/{project_id}/issues/             - raise an issue at a sheet point or model selection
    POST   /markups/{markup_id}/issues/               - raise an issue from a markup (markup stays linked)
    GET    /records/{kind}/{record_id}                - a record's anchor, its resolution and links
    PUT    /records/{kind}/{record_id}                - pin an existing record
    DELETE /records/{kind}/{record_id}                - unpin a record
    GET    /documents/{document_id}/pages/{page}/pins - issue pins on a sheet page (carry-over included)
    GET    /models/{model_id}/markers                 - issue markers of a model
    POST   /validate                                  - resolve an anchor without saving it

Reads need ``issue_anchors.read`` (VIEWER); writes ``issue_anchors.write``
(EDITOR). Every handler checks project access on the resolved target before
returning or changing anything.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.issue_anchors.schemas import (
    AnchoredIssueCreate,
    AnchoredRecord,
    AnchorResolution,
    AnchorValidateRequest,
    LocationAnchor,
    MarkupIssueCreate,
    ModelMarkersResponse,
    RecordCandidateListResponse,
    SheetPinsResponse,
)
from app.modules.issue_anchors.service import IssueAnchorService

router = APIRouter(tags=["issue-anchors"])

_READ = Depends(RequirePermission("issue_anchors.read"))
_WRITE = Depends(RequirePermission("issue_anchors.write"))


def _get_service(session: SessionDep) -> IssueAnchorService:
    return IssueAnchorService(session)


def _kinds(raw: str | None) -> set[str] | None:
    if not raw:
        return None
    return {k.strip() for k in raw.split(",") if k.strip()} or None


@router.post("/projects/{project_id}/issues/", response_model=AnchoredRecord, status_code=201, dependencies=[_WRITE])
async def create_issue(
    project_id: uuid.UUID,
    data: AnchoredIssueCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    service: IssueAnchorService = Depends(_get_service),
) -> AnchoredRecord:
    """Raise an RFI, NCR, punch item, inspection, task or BCF topic at a place."""
    await verify_project_access(project_id, user_id, session)
    record = await service.create_issue(project_id, data, user_id)
    await session.commit()
    return record


@router.post("/markups/{markup_id}/issues/", response_model=AnchoredRecord, status_code=201, dependencies=[_WRITE])
async def create_issue_from_markup(
    markup_id: uuid.UUID,
    data: MarkupIssueCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    service: IssueAnchorService = Depends(_get_service),
) -> AnchoredRecord:
    """Raise an issue from a markup; the markup keeps a link to it."""
    markup = await service.repo.markup(markup_id)
    if markup is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Markup not found")
    await verify_project_access(markup.project_id, user_id, session)
    record = await service.create_from_markup(markup, data, user_id)
    await session.commit()
    return record


@router.get("/projects/{project_id}/records", response_model=RecordCandidateListResponse, dependencies=[_READ])
async def search_records(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    kinds: str | None = Query(default=None, description="Comma-separated kinds: rfi,ncr,punch,inspection,task"),
    q: str | None = Query(default=None, max_length=200),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=500),
    service: IssueAnchorService = Depends(_get_service),
) -> RecordCandidateListResponse:
    """Existing records to pin onto a sheet or model (searchable picker)."""
    await verify_project_access(project_id, user_id, session)
    rows = await service.candidates(project_id, _kinds(kinds), q)
    return RecordCandidateListResponse(items=rows[offset : offset + limit], total=len(rows), offset=offset, limit=limit)


@router.get("/records/{kind}/{record_id}", response_model=AnchoredRecord, dependencies=[_READ])
async def get_record_anchor(
    kind: str,
    record_id: str,
    user_id: CurrentUserId,
    session: SessionDep,
    service: IssueAnchorService = Depends(_get_service),
) -> AnchoredRecord:
    """A record's anchor, what it resolves to today and where to open it."""
    row = await service.check_record_access(kind, record_id)
    await verify_project_access(row.project_id, user_id, session)
    return (await service.get_record(kind, record_id))[1]


@router.put("/records/{kind}/{record_id}", response_model=AnchoredRecord, dependencies=[_WRITE])
async def set_record_anchor(
    kind: str,
    record_id: str,
    anchor: LocationAnchor,
    user_id: CurrentUserId,
    session: SessionDep,
    service: IssueAnchorService = Depends(_get_service),
) -> AnchoredRecord:
    """Pin an existing record on a sheet and/or in a model."""
    row = await service.check_record_access(kind, record_id)
    await verify_project_access(row.project_id, user_id, session)
    record = await service.set_anchor(kind, record_id, anchor, user_id)
    await session.commit()
    return record


@router.delete("/records/{kind}/{record_id}", status_code=204, dependencies=[_WRITE])
async def clear_record_anchor(
    kind: str,
    record_id: str,
    user_id: CurrentUserId,
    session: SessionDep,
    service: IssueAnchorService = Depends(_get_service),
) -> None:
    """Unpin a record; the record itself stays."""
    row = await service.check_record_access(kind, record_id)
    await verify_project_access(row.project_id, user_id, session)
    await service.clear_anchor(kind, record_id, user_id)
    await session.commit()


@router.get("/documents/{document_id}/pages/{page}/pins", response_model=SheetPinsResponse, dependencies=[_READ])
async def sheet_pins(
    document_id: str,
    page: int,
    user_id: CurrentUserId,
    session: SessionDep,
    kinds: str | None = Query(default=None, description="Comma-separated kinds: rfi,ncr,punch,inspection,task"),
    state: str | None = Query(default=None, pattern=r"^(open|closed|all)$"),
    service: IssueAnchorService = Depends(_get_service),
) -> SheetPinsResponse:
    """Issue pins of every type on a sheet page, with pins of earlier revisions carried over."""
    document = await service.repo.document(document_id)
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    await verify_project_access(document.project_id, user_id, session)
    return await service.sheet_pins(document, page, kinds=_kinds(kinds), state=state)


@router.get("/models/{model_id}/markers", response_model=ModelMarkersResponse, dependencies=[_READ])
async def model_markers(
    model_id: str,
    user_id: CurrentUserId,
    session: SessionDep,
    kinds: str | None = Query(default=None),
    state: str | None = Query(default=None, pattern=r"^(open|closed|all)$"),
    service: IssueAnchorService = Depends(_get_service),
) -> ModelMarkersResponse:
    """Issue markers of every type in a model, at their elements' bounding box centres."""
    bim_model = await service.repo.bim_model(model_id)
    if bim_model is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found")
    await verify_project_access(bim_model.project_id, user_id, session)
    return await service.model_markers(bim_model, kinds=_kinds(kinds), state=state)


@router.post("/validate", response_model=AnchorResolution, dependencies=[_READ])
async def validate_anchor(
    data: AnchorValidateRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: IssueAnchorService = Depends(_get_service),
) -> AnchorResolution:
    """Resolve an anchor without saving it (deleted sheet, version, model or elements)."""
    try:
        project_id = uuid.UUID(data.project_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found") from exc
    await verify_project_access(project_id, user_id, session)
    return await service.resolve(project_id, data.anchor.model_dump(mode="json"))
