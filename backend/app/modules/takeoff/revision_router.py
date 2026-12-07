"""Revision endpoints: timeline, linework analysis, sheet diff, delta ledger.

Every endpoint is read-only and checks project access first. Nothing here
writes a measurement; changes become proposals the existing carry-over flow
applies after a human confirms.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.takeoff import revision_service as rs
from app.modules.takeoff.service import TakeoffService

router = APIRouter(tags=["takeoff-revisions"])

_READ = [Depends(RequirePermission("takeoff.read"))]


def _service(session: SessionDep) -> TakeoffService:
    return TakeoffService(session)


class PairRequest(BaseModel):
    """Two revisions of a drawing to compare."""

    project_id: uuid.UUID
    from_document_id: str = Field(..., min_length=1, max_length=255)
    to_document_id: str = Field(..., min_length=1, max_length=255)
    align: Literal["none", "auto"] = "auto"
    page_map: dict[int, int] | None = Field(default=None, max_length=2000)


class PageDiffRequest(PairRequest):
    """One sheet of the old revision whose changed linework is wanted."""

    old_page: int = Field(..., ge=1, le=100000)


@router.get("/revisions/timeline/", dependencies=_READ)
async def revision_timeline(
    project_id: uuid.UUID = Query(...),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    service: TakeoffService = Depends(_service),
    session: SessionDep = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    """Drawing series of the project with numbered versions and duplicate detection by content hash."""
    await verify_project_access(project_id, str(user_id), session)
    return await rs.project_timeline(service, project_id)


@router.post("/revisions/analyze/", dependencies=_READ)
async def analyze_revisions(
    body: PairRequest,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    service: TakeoffService = Depends(_service),
    session: SessionDep = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    """Per sheet and per measurement: did the linework under it change, and what to do about it."""
    await verify_project_access(body.project_id, str(user_id), session)
    return await rs.analyze_revisions(
        service, body.project_id, body.from_document_id, body.to_document_id, align=body.align, page_map=body.page_map
    )


@router.post("/revisions/page-diff/", dependencies=_READ)
async def revision_page_diff(
    body: PageDiffRequest,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    service: TakeoffService = Depends(_service),
    session: SessionDep = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    """Added and removed linework of one sheet pair, in the new sheet's page space, for the overlay."""
    await verify_project_access(body.project_id, str(user_id), session)
    return await rs.page_diff(
        service,
        body.project_id,
        body.from_document_id,
        body.to_document_id,
        body.old_page,
        align=body.align,
        page_map=body.page_map,
    )


@router.get("/revisions/ledger/", dependencies=_READ)
async def revision_ledger(
    project_id: uuid.UUID = Query(...),
    from_document_id: str = Query(..., min_length=1, max_length=255),
    to_document_id: str = Query(..., min_length=1, max_length=255),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    service: TakeoffService = Depends(_service),
    session: SessionDep = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    """Quantity deltas per condition and BOQ cost impact between two revisions."""
    await verify_project_access(project_id, str(user_id), session)
    return await rs.delta_ledger(service, project_id, from_document_id, to_document_id)
