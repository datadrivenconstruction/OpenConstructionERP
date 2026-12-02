# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Site notices API, auto-mounted at ``/api/v1/site-notices/``.

Every endpoint is project-scoped through :func:`verify_project_access`; a
notice on a project the caller cannot see answers 404.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile

from app.core.site_notice_presets import NOTICE_KINDS, all_presets, get_preset
from app.dependencies import (
    CurrentUserId,
    RequirePermission,
    SessionDep,
    accessible_project_ids,
    verify_project_access,
)
from app.modules.site_notices import norms
from app.modules.site_notices.models import SiteNotice
from app.modules.site_notices.photo_draft import PhotoDraftService
from app.modules.site_notices.schemas import (
    CandidateListResponse,
    CandidateOut,
    NoticeCreate,
    NoticeEscalate,
    NoticeListOut,
    NoticeOut,
    NoticeRespond,
    NoticeUpdate,
    PhotoDraftConfirm,
    PhotoDraftProposalOut,
    PhotoDraftRequest,
    RemarkIn,
    RemarkOut,
    RemarkUpdate,
    RemarkVerify,
    StatsOut,
)
from app.modules.site_notices.service import SiteNoticeService, notice_overdue, remark_overdue
from app.modules.site_notices.sources import SOURCE_TYPES, candidates

router = APIRouter(tags=["site-notices"])

_MEDIA = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def _out(notice: SiteNotice) -> NoticeOut:
    remarks = [
        RemarkOut.model_validate(r).model_copy(update={"is_overdue": remark_overdue(r, notice.status)})
        for r in notice.remarks or []
    ]
    out = NoticeOut.model_validate(notice, from_attributes=True)
    return out.model_copy(
        update={
            "remarks": remarks,
            "recipient_user_ids": [str(u) for u in notice.recipient_user_ids or []],
            "is_overdue": notice_overdue(notice),
            "open_remarks": sum(1 for r in notice.remarks or [] if r.status != "verified"),
            "validation_warnings": getattr(notice, "validation_warnings", []),
        }
    )


async def _load(notice_id: uuid.UUID, user_id: str, session: Any) -> tuple[SiteNoticeService, SiteNotice]:
    svc = SiteNoticeService(session)
    notice = await svc.get(notice_id)
    await verify_project_access(notice.project_id, user_id, session)
    return svc, notice


def _file(data: bytes, filename: str, fmt: str) -> Response:
    return Response(
        content=data,
        media_type=_MEDIA[fmt],
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── Meta ────────────────────────────────────────────────────────────────


@router.get("/presets", dependencies=[Depends(RequirePermission("site_notices.read"))])
async def list_presets() -> dict[str, Any]:
    """Country presets with their fields, signatures and per-kind wording."""
    return {"kinds": list(NOTICE_KINDS), "sources": list(SOURCE_TYPES), "presets": all_presets()}


@router.get("/presets/{code}", dependencies=[Depends(RequirePermission("site_notices.read"))])
async def get_one_preset(code: str) -> dict[str, Any]:
    return get_preset(code)


@router.get("/norms/search", dependencies=[Depends(RequirePermission("site_notices.read"))])
async def search_norms(
    session: SessionDep,
    q: str = Query(..., min_length=1, max_length=200),
    country: str | None = Query(default=None, max_length=8),
) -> dict[str, Any]:
    """Clauses from the norms registry; ``available=False`` means free text only."""
    found = await norms.search(session, q, country=country)
    return {"available": norms.available(), "items": [c.as_dict() for c in found]}


# ── Register ────────────────────────────────────────────────────────────


@router.get("/", response_model=NoticeListOut, dependencies=[Depends(RequirePermission("site_notices.read"))])
async def list_notices(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID | None = Query(default=None),
    status: str | None = Query(default=None, max_length=20),
    kind: str | None = Query(default=None, max_length=40),
    source_type: str | None = Query(default=None, max_length=40),
    source_id: str | None = Query(default=None, max_length=64),
) -> NoticeListOut:
    if project_id is not None:
        await verify_project_access(project_id, user_id, session)
    allowed = await accessible_project_ids(session, user_id)
    rows = await SiteNoticeService(session).list(
        allowed,
        project_id=project_id,
        status_filter=status,
        kind=kind,
        source_type=source_type,
        source_id=source_id,
    )
    items = [_out(n) for n in rows]
    return NoticeListOut(items=items, total=len(items))


@router.get("/stats", response_model=StatsOut, dependencies=[Depends(RequirePermission("site_notices.read"))])
async def notice_stats(
    session: SessionDep, user_id: CurrentUserId, project_id: uuid.UUID | None = Query(default=None)
) -> StatsOut:
    """Open / overdue / closed and average days to close, per contractor."""
    if project_id is not None:
        await verify_project_access(project_id, user_id, session)
    allowed = await accessible_project_ids(session, user_id)
    return StatsOut(**await SiteNoticeService(session).stats(allowed, project_id))


@router.get(
    "/candidates", response_model=CandidateListResponse, dependencies=[Depends(RequirePermission("site_notices.read"))]
)
async def list_candidates(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    source_type: str = Query(..., max_length=40),
    ids: str | None = Query(default=None, max_length=10000, description="Comma-separated source ids"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=500),
) -> CandidateListResponse:
    """Remarks a notice can be drafted from: open records of a register, or exactly the ones named."""
    await verify_project_access(project_id, user_id, session)
    wanted = [i.strip() for i in ids.split(",") if i.strip()] if ids else None
    rows = await candidates(session, project_id, source_type, wanted)
    cited = await SiteNoticeService(session).notices_citing(project_id, source_type)
    return CandidateListResponse(
        items=[CandidateOut(**r, in_notices=cited.get(r["source_id"], [])) for r in rows[offset : offset + limit]],
        total=len(rows),
        offset=offset,
        limit=limit,
    )


@router.post(
    "/", response_model=NoticeOut, status_code=201, dependencies=[Depends(RequirePermission("site_notices.create"))]
)
async def create_notice(data: NoticeCreate, session: SessionDep, user_id: CurrentUserId) -> NoticeOut:
    await verify_project_access(data.project_id, user_id, session)
    notice = await SiteNoticeService(session).create(data, user_id)
    await session.commit()
    await session.refresh(notice)
    return _out(notice)


@router.post(
    "/photo-draft/suggest",
    response_model=PhotoDraftProposalOut,
    dependencies=[Depends(RequirePermission("site_notices.create"))],
)
async def photo_draft_suggest(data: PhotoDraftRequest, session: SessionDep, user_id: CurrentUserId) -> dict[str, Any]:
    """Proposals for a notice from photos, each with a confidence; nothing is created until confirmed."""
    await verify_project_access(data.project_id, user_id, session)
    proposal = await PhotoDraftService(session).suggest(data, user_id)
    await session.commit()
    return proposal


@router.post(
    "/photo-draft/confirm",
    response_model=NoticeOut,
    status_code=201,
    dependencies=[Depends(RequirePermission("site_notices.create"))],
)
async def photo_draft_confirm(data: PhotoDraftConfirm, session: SessionDep, user_id: CurrentUserId) -> NoticeOut:
    """Create the draft notice from the reviewed proposals and link the photos to it."""
    await verify_project_access(data.project_id, user_id, session)
    notice = await PhotoDraftService(session).confirm(data, user_id)
    await session.commit()
    await session.refresh(notice)
    return _out(notice)


@router.get("/{notice_id}", response_model=NoticeOut, dependencies=[Depends(RequirePermission("site_notices.read"))])
async def get_notice(notice_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> NoticeOut:
    _svc, notice = await _load(notice_id, user_id, session)
    return _out(notice)


@router.patch(
    "/{notice_id}", response_model=NoticeOut, dependencies=[Depends(RequirePermission("site_notices.update"))]
)
async def update_notice(
    notice_id: uuid.UUID, data: NoticeUpdate, session: SessionDep, user_id: CurrentUserId
) -> NoticeOut:
    svc, notice = await _load(notice_id, user_id, session)
    await svc.update(notice, data)
    await session.commit()
    await session.refresh(notice)
    return _out(notice)


@router.delete("/{notice_id}", status_code=204, dependencies=[Depends(RequirePermission("site_notices.delete"))])
async def delete_notice(notice_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> Response:
    svc, notice = await _load(notice_id, user_id, session)
    await svc.delete(notice)
    await session.commit()
    return Response(status_code=204)


@router.post(
    "/{notice_id}/remarks", response_model=NoticeOut, dependencies=[Depends(RequirePermission("site_notices.update"))]
)
async def add_remark(notice_id: uuid.UUID, data: RemarkIn, session: SessionDep, user_id: CurrentUserId) -> NoticeOut:
    svc, notice = await _load(notice_id, user_id, session)
    await svc.add_remark(notice, data)
    await session.commit()
    await session.refresh(notice)
    return _out(notice)


@router.patch(
    "/{notice_id}/remarks/{remark_id}",
    response_model=NoticeOut,
    dependencies=[Depends(RequirePermission("site_notices.update"))],
)
async def update_remark(
    notice_id: uuid.UUID, remark_id: uuid.UUID, data: RemarkUpdate, session: SessionDep, user_id: CurrentUserId
) -> NoticeOut:
    svc, notice = await _load(notice_id, user_id, session)
    await svc.update_remark(notice, remark_id, data)
    await session.commit()
    await session.refresh(notice)
    return _out(notice)


@router.delete(
    "/{notice_id}/remarks/{remark_id}",
    response_model=NoticeOut,
    dependencies=[Depends(RequirePermission("site_notices.update"))],
)
async def delete_remark(
    notice_id: uuid.UUID, remark_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId
) -> NoticeOut:
    svc, notice = await _load(notice_id, user_id, session)
    await svc.delete_remark(notice, remark_id)
    await session.commit()
    await session.refresh(notice)
    return _out(notice)


# ── Documents ───────────────────────────────────────────────────────────


@router.get("/{notice_id}/problems", dependencies=[Depends(RequirePermission("site_notices.read"))])
async def issue_problems(notice_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> dict[str, Any]:
    """What stops a draft from being issued."""
    svc, notice = await _load(notice_id, user_id, session)
    return {"problems": svc.issue_problems(notice) if notice.status == "draft" else []}


@router.get("/{notice_id}/file.{fmt}", dependencies=[Depends(RequirePermission("site_notices.read"))])
async def download_notice(notice_id: uuid.UUID, fmt: str, session: SessionDep, user_id: CurrentUserId) -> Response:
    """The notice as PDF or Word: a draft renders a preview, an issued notice returns the stored file."""
    if fmt not in _MEDIA:
        raise HTTPException(status_code=404, detail="Unknown format")
    svc, notice = await _load(notice_id, user_id, session)
    stored = await svc.stored_file(notice, fmt)
    if stored is None:
        try:
            data, filename = await svc.render(notice, fmt)
        except ImportError as exc:
            raise HTTPException(status_code=503, detail="Word output is not installed on this server") from exc
    else:
        data, filename = stored
    return _file(data, filename, fmt)


@router.post(
    "/{notice_id}/issue", response_model=NoticeOut, dependencies=[Depends(RequirePermission("site_notices.issue"))]
)
async def issue_notice(notice_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> NoticeOut:
    svc, notice = await _load(notice_id, user_id, session)
    await svc.issue(notice, user_id)
    await session.commit()
    await session.refresh(notice)
    return _out(notice)


@router.post(
    "/{notice_id}/withdraw", response_model=NoticeOut, dependencies=[Depends(RequirePermission("site_notices.verify"))]
)
async def withdraw_notice(
    notice_id: uuid.UUID, data: NoticeEscalate, session: SessionDep, user_id: CurrentUserId
) -> NoticeOut:
    svc, notice = await _load(notice_id, user_id, session)
    await svc.withdraw(notice, user_id, data.reason)
    await session.commit()
    await session.refresh(notice)
    return _out(notice)


# ── Contractor reply and verification ───────────────────────────────────


@router.post(
    "/{notice_id}/respond", response_model=NoticeOut, dependencies=[Depends(RequirePermission("site_notices.respond"))]
)
async def respond_notice(
    notice_id: uuid.UUID, data: NoticeRespond, session: SessionDep, user_id: CurrentUserId
) -> NoticeOut:
    svc, notice = await _load(notice_id, user_id, session)
    await svc.respond(notice, data, user_id)
    await session.commit()
    await session.refresh(notice)
    return _out(notice)


@router.post(
    "/{notice_id}/remarks/{remark_id}/evidence",
    response_model=NoticeOut,
    dependencies=[Depends(RequirePermission("site_notices.respond"))],
)
async def upload_evidence(
    notice_id: uuid.UUID,
    remark_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    file: UploadFile = File(...),
    caption: str | None = Form(default=None, max_length=500),
) -> NoticeOut:
    """Attach a photo showing the remark rectified."""
    svc, notice = await _load(notice_id, user_id, session)
    await svc.add_evidence(notice, remark_id, file, user_id, caption)
    await session.commit()
    await session.refresh(notice)
    return _out(notice)


@router.post(
    "/{notice_id}/remarks/{remark_id}/verify",
    response_model=NoticeOut,
    dependencies=[Depends(RequirePermission("site_notices.verify"))],
)
async def verify_remark(
    notice_id: uuid.UUID, remark_id: uuid.UUID, data: RemarkVerify, session: SessionDep, user_id: CurrentUserId
) -> NoticeOut:
    svc, notice = await _load(notice_id, user_id, session)
    await svc.verify_remark(notice, remark_id, data, user_id)
    await session.commit()
    await session.refresh(notice)
    return _out(notice)


@router.post(
    "/{notice_id}/escalate", response_model=NoticeOut, dependencies=[Depends(RequirePermission("site_notices.verify"))]
)
async def escalate_notice(
    notice_id: uuid.UUID, data: NoticeEscalate, session: SessionDep, user_id: CurrentUserId
) -> NoticeOut:
    svc, notice = await _load(notice_id, user_id, session)
    await svc.escalate(notice, user_id, data.reason)
    await session.commit()
    await session.refresh(notice)
    return _out(notice)
