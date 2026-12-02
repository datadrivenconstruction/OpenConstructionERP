# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issues register API, mounted at ``/api/v1/issues/``.

Authenticated routes check project access and ``issues.*``; each source in
the union is further gated by that module's own read permission. The
``/public/{token}/...`` routes serve guest links and are rate limited like
the document share routes.
"""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select

from app.core.events import publish_after_commit
from app.core.i18n import get_locale
from app.core.rate_limiter import SHARE_LINK_TOKEN_MAX_PER_MINUTE, client_identifier, share_link_limiter
from app.dependencies import CurrentUserId, CurrentUserPayload, RequirePermission, SessionDep, verify_project_access
from app.modules.documents.share_models import DocumentShareLink
from app.modules.issues import guest
from app.modules.issues import service as svc
from app.modules.issues.models import IssueGuestResponse
from app.modules.issues.schemas import (
    ExportRequest,
    ExportResponse,
    GuestAccessRequest,
    GuestIssueListResponse,
    GuestLinkInfo,
    GuestResponseCreate,
    GuestResponseInternalOut,
    GuestResponseListResponse,
    GuestResponseOut,
    IssueFilters,
    IssueKpisResponse,
    IssueListResponse,
    IssueShareCreate,
    SavedViewCreate,
    SavedViewOut,
    SavedViewUpdate,
    ShareLinkEventListResponse,
    ShareLinkEventOut,
    ShareLinkListResponse,
    ShareLinkOut,
)

router = APIRouter(tags=["issues"])

_SORT = "^(priority|due|created)$"


def _filters(
    source: list[str] | None = Query(default=None),
    status_: list[str] | None = Query(default=None, alias="status"),
    priority: list[str] | None = Query(default=None),
    assignee: str | None = Query(default=None, max_length=255),
    company: str | None = Query(default=None, max_length=255),
    assigned_to_me: bool = False,
    issued_by_me: bool = False,
    my_team: bool = False,
    overdue: bool = False,
    due_this_week: bool = False,
    due_from: date | None = None,
    due_to: date | None = None,
    document_id: str | None = Query(default=None, max_length=64),
    file_version_id: str | None = Query(default=None, max_length=64),
    location: str | None = Query(default=None, max_length=200),
    q: str | None = Query(default=None, max_length=200),
    stale_only: bool = False,
) -> IssueFilters:
    return IssueFilters(
        sources=source,
        statuses=status_,
        priorities=priority,
        assignee=assignee,
        company=company,
        assigned_to_me=assigned_to_me,
        issued_by_me=issued_by_me,
        my_team=my_team,
        overdue=overdue,
        due_this_week=due_this_week,
        due_from=due_from,
        due_to=due_to,
        document_id=document_id,
        file_version_id=file_version_id,
        location=location,
        q=q,
        stale_only=stale_only,
    )


# ── register ─────────────────────────────────────────────────────────────────


@router.get("/", response_model=IssueListResponse, dependencies=[Depends(RequirePermission("issues.read"))])
async def list_issues(
    session: SessionDep,
    payload: CurrentUserPayload,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    filters: IssueFilters = Depends(_filters),
    sort: str = Query(default="priority", pattern=_SORT),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=svc.MAX_PAGE),
    as_of: date | None = None,
) -> IssueListResponse:
    """One page of the unified register, with counts over the whole filtered set."""
    await verify_project_access(project_id, user_id, session)
    return await svc.list_issues(
        session,
        project_id,
        svc.Viewer.from_payload(payload),
        filters,
        sort=sort,
        offset=offset,
        limit=limit,
        as_of=as_of,
    )


@router.get("/kpis/", response_model=IssueKpisResponse, dependencies=[Depends(RequirePermission("issues.read"))])
async def issue_kpis(
    session: SessionDep,
    payload: CurrentUserPayload,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    as_of: date | None = None,
) -> IssueKpisResponse:
    """Open, overdue and average days to close, by source and by company."""
    await verify_project_access(project_id, user_id, session)
    return await svc.kpis(session, project_id, svc.Viewer.from_payload(payload), as_of=as_of)


@router.get("/checks/", dependencies=[Depends(RequirePermission("issues.read"))])
async def issue_checks(
    session: SessionDep,
    payload: CurrentUserPayload,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
) -> dict:
    """Run the ``issues`` validation rule set over the open register."""
    from app.core.validation.engine import ValidationContext
    from app.modules.issues.validators import RULES

    await verify_project_access(project_id, user_id, session)
    page = await svc.list_issues(
        session, project_id, svc.Viewer.from_payload(payload), IssueFilters(), limit=svc.MAX_PAGE
    )
    ctx = ValidationContext(
        data={"items": [i.model_dump(mode="json") for i in page.items], "as_of": page.as_of.isoformat()},
        metadata={"locale": get_locale()},
    )
    results = []
    for rule in RULES:
        results.extend(r for r in await rule().validate(ctx) if not r.passed)
    return {
        "checked": len(page.items),
        "failed": [
            {"rule_id": r.rule_id, "severity": str(r.severity), "message": r.message, "issue_id": r.element_ref}
            for r in results
        ],
    }


# ── saved views ──────────────────────────────────────────────────────────────


def _view_out(view: object, user_id: str) -> SavedViewOut:
    out = SavedViewOut.model_validate(view)
    out.is_mine = str(out.owner_id) == str(uuid.UUID(str(user_id)))
    return out


@router.get("/views/", response_model=list[SavedViewOut], dependencies=[Depends(RequirePermission("issues.read"))])
async def list_views(session: SessionDep, user_id: CurrentUserId, project_id: uuid.UUID = Query(...)) -> list:
    await verify_project_access(project_id, user_id, session)
    return [_view_out(v, user_id) for v in await svc.list_views(session, project_id, user_id)]


@router.post(
    "/views/",
    response_model=SavedViewOut,
    status_code=201,
    dependencies=[Depends(RequirePermission("issues.views.write"))],
)
async def create_view(body: SavedViewCreate, session: SessionDep, user_id: CurrentUserId) -> SavedViewOut:
    await verify_project_access(body.project_id, user_id, session)
    return _view_out(await svc.create_view(session, body, user_id), user_id)


@router.patch(
    "/views/{view_id}/", response_model=SavedViewOut, dependencies=[Depends(RequirePermission("issues.views.write"))]
)
async def update_view(
    view_id: uuid.UUID, body: SavedViewUpdate, session: SessionDep, user_id: CurrentUserId
) -> SavedViewOut:
    view = await svc.get_view(session, view_id, user_id)
    await verify_project_access(view.project_id, user_id, session)
    return _view_out(await svc.update_view(session, view_id, body, user_id), user_id)


@router.delete("/views/{view_id}/", status_code=204, dependencies=[Depends(RequirePermission("issues.views.write"))])
async def delete_view(view_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> None:
    view = await svc.get_view(session, view_id, user_id)
    await verify_project_access(view.project_id, user_id, session)
    await svc.delete_view(session, view_id, user_id)


# ── export ───────────────────────────────────────────────────────────────────


@router.post("/export/", response_model=ExportResponse, dependencies=[Depends(RequirePermission("issues.export"))])
async def export_register(
    body: ExportRequest, session: SessionDep, payload: CurrentUserPayload, user_id: CurrentUserId
) -> ExportResponse:
    """Export the filtered register as a workbook or PDF and file it as a project document."""
    from app.modules.issues.export import store_export

    await verify_project_access(body.project_id, user_id, session)
    filters, sort = body.filters, body.sort
    if body.view_id is not None:
        view = await svc.get_view(session, body.view_id, user_id)
        if view.project_id != body.project_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Saved view not found")
        filters, sort = IssueFilters(**(view.filters or {})), view.sort
    viewer = svc.Viewer.from_payload(payload)
    reg = await svc.build_register(session, body.project_id, viewer, filters, sort=sort)
    items = await svc.to_out(session, body.project_id, reg, reg.rows)
    doc = await store_export(
        session, project_id=body.project_id, items=items, fmt=body.format, locale=get_locale(), user_id=user_id
    )
    publish_after_commit(
        session,
        "issues.register.exported",
        {
            "project_id": str(body.project_id),
            "document_id": str(doc.id),
            "format": body.format,
            "rows": len(items),
            "exported_by": user_id,
        },
        source_module="oe_issues",
    )
    return ExportResponse(
        document_id=doc.id, name=doc.name, rows=len(items), download_url=f"/api/v1/documents/{doc.id}/download/"
    )


# ── guest links (team side) ──────────────────────────────────────────────────


def _link_out(link: DocumentShareLink) -> ShareLinkOut:
    return ShareLinkOut(
        id=link.id,
        scope=link.scope,
        permission=link.permission,
        label=link.label,
        document_id=link.document_id,
        folder_id=link.folder_id,
        saved_view_id=link.saved_view_id,
        has_password=bool(link.password_hash),
        expires_at=link.expires_at,
        revoked=link.revoked,
        created_at=link.created_at,
        last_accessed_at=link.last_accessed_at,
        access_count=link.download_count or 0,
        public_url=f"/share/issues/{link.token}",
    )


async def _issue_link(session: SessionDep, link_id: uuid.UUID, user_id: str) -> DocumentShareLink:
    link = await session.get(DocumentShareLink, link_id)
    if link is None or link.scope != "issue_set" or link.project_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Share link not found")
    await verify_project_access(link.project_id, user_id, session)
    return link


@router.post(
    "/share-links/",
    response_model=ShareLinkOut,
    status_code=201,
    dependencies=[Depends(RequirePermission("issues.share"))],
)
async def create_issue_share(
    body: IssueShareCreate, session: SessionDep, payload: CurrentUserPayload, user_id: CurrentUserId
) -> ShareLinkOut:
    """Share an issue set with someone outside the project."""
    await verify_project_access(body.project_id, user_id, session)
    link = await guest.create_issue_share(session, body, svc.Viewer.from_payload(payload))
    return _link_out(link)


@router.get(
    "/share-links/", response_model=ShareLinkListResponse, dependencies=[Depends(RequirePermission("issues.read"))]
)
async def list_issue_shares(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=500),
) -> ShareLinkListResponse:
    from app.modules.documents.share_service import list_links_for_project

    await verify_project_access(project_id, user_id, session)
    links = await list_links_for_project(session, project_id, scope="issue_set")
    return ShareLinkListResponse(
        items=[_link_out(link) for link in links[offset : offset + limit]], total=len(links), offset=offset, limit=limit
    )


@router.delete("/share-links/{link_id}/", status_code=204, dependencies=[Depends(RequirePermission("issues.share"))])
async def revoke_issue_share(link_id: uuid.UUID, request: Request, session: SessionDep, user_id: CurrentUserId) -> None:
    from app.modules.documents.share_service import revoke_link

    link = await _issue_link(session, link_id, user_id)
    await revoke_link(session, link, request=request)
    publish_after_commit(
        session,
        "issues.share_link.revoked",
        {"project_id": str(link.project_id), "share_link_id": str(link.id), "revoked_by": user_id},
        source_module="oe_issues",
    )


@router.get(
    "/share-links/{link_id}/events/",
    response_model=ShareLinkEventListResponse,
    dependencies=[Depends(RequirePermission("issues.read"))],
)
async def issue_share_events(
    link_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=500),
) -> ShareLinkEventListResponse:
    from app.modules.documents.share_service import list_link_events

    link = await _issue_link(session, link_id, user_id)
    events = await list_link_events(session, link.id)
    return ShareLinkEventListResponse(
        items=[ShareLinkEventOut.model_validate(e) for e in events[offset : offset + limit]],
        total=len(events),
        offset=offset,
        limit=limit,
    )


@router.get(
    "/guest-responses/",
    response_model=GuestResponseListResponse,
    dependencies=[Depends(RequirePermission("issues.read"))],
)
async def list_guest_responses(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    issue_id: str | None = Query(default=None, max_length=80, description="'<source>:<id>'"),
    unacknowledged: bool = False,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=500),
) -> GuestResponseListResponse:
    await verify_project_access(project_id, user_id, session)
    stmt = select(IssueGuestResponse).where(IssueGuestResponse.project_id == project_id)
    if issue_id and ":" in issue_id:
        source, source_id = issue_id.split(":", 1)
        stmt = stmt.where(IssueGuestResponse.source == source, IssueGuestResponse.source_id == source_id)
    if unacknowledged:
        stmt = stmt.where(IssueGuestResponse.acknowledged.is_(False))
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (
        await session.execute(stmt.order_by(IssueGuestResponse.created_at.desc()).offset(offset).limit(limit))
    ).scalars()
    return GuestResponseListResponse(
        items=[GuestResponseInternalOut.model_validate(r) for r in rows], total=total, offset=offset, limit=limit
    )


@router.post(
    "/guest-responses/{response_id}/acknowledge/",
    response_model=GuestResponseInternalOut,
    dependencies=[Depends(RequirePermission("issues.respond_ack"))],
)
async def acknowledge_guest_response(
    response_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId
) -> GuestResponseInternalOut:
    reply = await session.get(IssueGuestResponse, response_id)
    if reply is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Response not found")
    await verify_project_access(reply.project_id, user_id, session)
    reply.acknowledged = True
    await session.flush()
    return GuestResponseInternalOut.model_validate(reply)


# ── guest links (public) ─────────────────────────────────────────────────────


def _throttle(request: Request, token: str) -> None:
    ok_ip, _ = share_link_limiter.is_allowed(f"ip:{client_identifier(request)}:{token}")
    ok_tok, _ = share_link_limiter.is_allowed(f"tok:{token}", max_requests=SHARE_LINK_TOKEN_MAX_PER_MINUTE)
    if not (ok_ip and ok_tok):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many attempts. Please wait a moment and try again.",
            headers={"Retry-After": "60"},
        )


@router.get("/public/{token}/", response_model=GuestLinkInfo)
async def guest_link_info(token: str, request: Request, session: SessionDep) -> GuestLinkInfo:
    """What a guest sees before the password: scope, permission, expiry."""
    from app.modules.documents.share_service import _is_expired, _load_link_by_token
    from app.modules.projects.models import Project

    _throttle(request, token)
    link = await _load_link_by_token(session, token)
    if link is None or link.revoked or link.scope != "issue_set":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Share link not found")
    project = await session.get(Project, link.project_id) if link.project_id else None
    return GuestLinkInfo(
        scope=link.scope,
        permission=link.permission,
        label=link.label,
        requires_password=bool(link.password_hash),
        expired=_is_expired(link),
        project_name=project.name if project is not None else None,
    )


@router.post("/public/{token}/issues/", response_model=GuestIssueListResponse)
async def guest_list_issues(
    token: str, body: GuestAccessRequest, request: Request, session: SessionDep
) -> GuestIssueListResponse:
    _throttle(request, token)
    return await guest.list_guest_issues(session, token=token, password=body.password, request=request)


@router.post("/public/{token}/issues/{issue_id}/responses/", response_model=GuestResponseOut, status_code=201)
async def guest_respond(
    token: str, issue_id: str, body: GuestResponseCreate, request: Request, session: SessionDep
) -> GuestResponseOut:
    """A guest comments on, or responds to, one issue of the shared set."""
    _throttle(request, token)
    reply = await guest.add_guest_response(session, token=token, issue_id=issue_id, data=body, request=request)
    return GuestResponseOut.model_validate(reply)
