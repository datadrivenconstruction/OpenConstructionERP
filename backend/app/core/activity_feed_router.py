# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Activity feed API router.

Endpoint:
    GET /api/v1/activity?project_id=...&limit=20&offset=0
"""

import logging
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.core.activity_feed import get_activity_feed
from app.dependencies import CurrentUserId, SessionDep, accessible_project_ids, verify_project_access

router = APIRouter(prefix="/api/v1/activity", tags=["Activity"])
logger = logging.getLogger(__name__)


@router.get("", response_model=list[dict[str, Any]])
async def activity_feed(
    session: SessionDep,
    _user_id: CurrentUserId,
    project_id: str | None = Query(default=None, description="Filter to a specific project"),
    limit: int = Query(default=50, ge=1, le=1000, description="Maximum entries to return"),
    offset: int = Query(default=0, ge=0, description="Pagination offset"),
) -> list[dict[str, Any]]:
    """Get a chronological feed of recent actions across all modules.

    Aggregates from the audit log with user name resolution.
    Each entry includes: type, entity_type, entity_id, title, action,
    user_id, user_name, timestamp, url, icon, details.
    """
    allowed = None
    if project_id:
        try:
            pid = uuid.UUID(project_id)
        except ValueError:
            raise HTTPException(status_code=404, detail="Project not found") from None
        await verify_project_access(pid, _user_id, session)
        project_id = str(pid)
    else:
        allowed = await accessible_project_ids(session, _user_id)
    return await get_activity_feed(
        session,
        project_id=project_id,
        limit=limit,
        offset=offset,
        viewer_id=_user_id,
        allowed_project_ids=allowed,
    )
