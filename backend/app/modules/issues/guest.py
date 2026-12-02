# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Guest links over an issue set, and what a guest may do through one.

A link is a ``DocumentShareLink`` with ``scope="issue_set"``: the same token,
password, expiry, revocation, rate limit and audit log as a document link.
What it shows is a filter, frozen at creation (``filter_spec``), or a saved
view that is re-read on every request so the link follows the view.

``view`` shows the set; ``comment`` adds a remark; ``respond`` adds a formal
response. Either kind is stored as an :class:`IssueGuestResponse` with the
identity the guest states, never written into the source record: the team
acknowledges it and acts on the record themselves.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import publish_after_commit
from app.modules.documents.share_models import DocumentShareLink
from app.modules.documents.share_service import create_share_link, open_link, record_event
from app.modules.issues.models import IssueGuestResponse, IssueSavedView
from app.modules.issues.presets import preset_for
from app.modules.issues.schemas import (
    GuestIssueListResponse,
    GuestIssueOut,
    GuestResponseCreate,
    GuestResponseOut,
    IssueFilters,
    IssueShareCreate,
)
from app.modules.issues.service import (
    Viewer,
    _project_country,
    build_register,
    freeze_filters,
    get_view,
    load_directory,
    to_out,
)

GUEST_PAGE_CAP = 500


async def create_issue_share(session: AsyncSession, data: IssueShareCreate, viewer: Viewer) -> DocumentShareLink:
    """Mint a guest link over a saved view or an explicit filter."""
    if data.view_id is None and data.filters is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="view_id or filters is required")
    directory = await load_directory(session, data.project_id, viewer.user_id)
    filters = data.filters or IssueFilters()
    if data.view_id is not None:
        view = await get_view(session, data.view_id, viewer.user_id)
        if view.project_id != data.project_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Saved view not found")
        filters = IssueFilters(**(view.filters or {}))
    frozen = freeze_filters(filters, viewer, directory)
    days = data.expires_in_days or int(preset_for(await _project_country(session, data.project_id))["guest_link_days"])
    link = await create_share_link(
        session,
        scope="issue_set",
        project_id=data.project_id,
        permission=data.permission,
        saved_view_id=data.view_id,
        filter_spec=frozen.model_dump(mode="json", exclude_defaults=True),
        label=data.label,
        created_by=uuid.UUID(str(viewer.user_id)),
        password=data.password,
        expires_in_days=days,
    )
    publish_after_commit(
        session,
        "issues.share_link.created",
        {
            "project_id": str(data.project_id),
            "share_link_id": str(link.id),
            "permission": link.permission,
            "saved_view_id": str(data.view_id) if data.view_id else None,
            "created_by": viewer.user_id,
        },
        source_module="oe_issues",
    )
    return link


async def _link_viewer(session: AsyncSession, link: DocumentShareLink) -> Viewer:
    """Read as nobody in particular, with the creator's role."""
    from app.modules.users.models import User

    role = (await session.execute(select(User.role).where(User.id == link.created_by))).scalar_one_or_none()
    if role is None:
        # The person who shared it is gone; the link shows nothing rather than everything.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Share link not found")
    return Viewer(user_id=None, role=role)


async def _link_filters(session: AsyncSession, link: DocumentShareLink) -> IssueFilters:
    if link.saved_view_id is not None:
        view = await session.get(IssueSavedView, link.saved_view_id)
        if view is not None and view.project_id == link.project_id:
            owner = Viewer(user_id=str(view.owner_id))
            directory = await load_directory(session, link.project_id, owner.user_id)
            try:
                return freeze_filters(IssueFilters(**(view.filters or {})), owner, directory)
            except HTTPException:
                pass  # the view was changed to "my team"; keep the set it was shared with
    return IssueFilters(**(link.filter_spec or {}))


async def _register_for(session: AsyncSession, link: DocumentShareLink, *, only: str | None = None) -> Any:
    filters = await _link_filters(session, link)
    if only is not None:
        filters = filters.model_copy(update={"ids": [only]})
    viewer = await _link_viewer(session, link)
    return await build_register(session, link.project_id, viewer, filters, sort="priority")


async def list_guest_issues(
    session: AsyncSession, *, token: str, password: str | None, request: Request | None
) -> GuestIssueListResponse:
    link = await open_link(session, token=token, password=password, scope="issue_set", request=request)
    reg = await _register_for(session, link)
    page = reg.rows[:GUEST_PAGE_CAP]
    items = await to_out(session, link.project_id, reg, page, names=False)
    responses = await _responses_by_issue(session, link)
    await record_event(session, link, "view", request=request, target_kind="issue_set", detail=f"{len(items)} issues")
    return GuestIssueListResponse(
        permission=link.permission,
        label=link.label,
        total=len(reg.rows),
        items=[
            GuestIssueOut(
                id=i.id,
                source=i.source,
                title=i.title,
                reference=i.reference,
                status=i.status,
                priority=i.priority,
                due_date=i.due_date,
                is_overdue=i.is_overdue,
                location=i.location,
                staleness=i.staleness,
                responses=responses.get(i.id, []),
            )
            for i in items
        ],
    )


async def _responses_by_issue(session: AsyncSession, link: DocumentShareLink) -> dict[str, list[GuestResponseOut]]:
    """Replies left through this link only: guests on different links do not read each other."""
    rows = (
        await session.execute(
            select(IssueGuestResponse)
            .where(IssueGuestResponse.share_link_id == link.id)
            .order_by(IssueGuestResponse.created_at)
        )
    ).scalars()
    out: dict[str, list[GuestResponseOut]] = {}
    for r in rows:
        out.setdefault(f"{r.source}:{r.source_id}", []).append(GuestResponseOut.model_validate(r))
    return out


async def add_guest_response(
    session: AsyncSession,
    *,
    token: str,
    issue_id: str,
    data: GuestResponseCreate,
    request: Request | None,
) -> IssueGuestResponse:
    """Store a guest's remark or response on one issue of the link's set and tell the assignee."""
    link = await open_link(session, token=token, password=data.password, scope="issue_set", request=request)
    if link.permission == "view":
        await record_event(session, link, "denied", request=request, target_kind="issue", target_id=issue_id[:64])
        await session.commit()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This link is view only")
    reg = await _register_for(session, link, only=issue_id)
    if not reg.rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Issue not found")
    row = reg.rows[0]
    kind = "response" if link.permission == "respond" else "comment"
    reply = IssueGuestResponse(
        project_id=link.project_id,
        share_link_id=link.id,
        source=row.source,
        source_id=row.raw_id,
        kind=kind,
        guest_name=data.guest_name.strip(),
        guest_email=data.guest_email.strip().lower(),
        guest_company=(data.guest_company or "").strip() or None,
        body=data.body.strip(),
    )
    session.add(reply)
    await session.flush()
    await record_event(
        session,
        link,
        kind if kind == "comment" else "respond",
        request=request,
        target_kind="issue",
        target_id=row.id[:64],
        guest_name=reply.guest_name,
        guest_email=reply.guest_email,
    )
    publish_after_commit(
        session,
        "issues.guest_response.created",
        {
            "response_id": str(reply.id),
            "project_id": str(link.project_id),
            "source": row.source,
            "source_id": row.raw_id,
            "kind": kind,
            "share_link_id": str(link.id),
            "guest_name": reply.guest_name,
            "guest_company": reply.guest_company,
            "title": row.title,
            "assignee": row.assignee,
        },
        source_module="oe_issues",
    )
    return reply
