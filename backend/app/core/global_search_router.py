# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Global search API router.

Endpoint:
    GET /api/v1/global-search?q=...&project_id=...&limit=20

The prefix used to be /api/v1/search, but the module-loader auto-mounts
``app.modules.search`` at the same /api/v1/search prefix. Both routers
work today because their child paths don't overlap, but adding a route
in one that collides with the other would silently shadow. The prefixes
are now distinct so that class of bug can't slip past code review.
"""

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Query

from app.core.global_search import global_search
from app.dependencies import CurrentUserId, SessionDep, accessible_project_ids, verify_project_access

router = APIRouter(prefix="/api/v1/global-search", tags=["Search"])
logger = logging.getLogger(__name__)


@router.get("", response_model=list[dict[str, Any]])
async def search(
    session: SessionDep,
    user_id: CurrentUserId,
    q: str = Query(default="", description="Search query string"),
    project_id: uuid.UUID | None = Query(default=None, description="Limit search to a specific project"),
    limit: int = Query(default=50, ge=1, le=500, description="Maximum results to return"),
) -> list[dict[str, Any]]:
    """Search across all modules - BOQ positions, contacts, documents, RFIs,
    tasks, cost items, meetings, inspections, and NCRs.

    Results are ranked by relevance score. Each result includes:
    module, type, id, title, subtitle, url, score. Project records come only
    from live projects the caller owns or is a member of (admins: all live).
    """
    if not q.strip():
        return []
    if project_id is not None:
        await verify_project_access(project_id, user_id, session)
    allowed = await accessible_project_ids(session, user_id, live_only=True)
    return await global_search(
        session,
        query=q,
        project_id=str(project_id) if project_id else None,
        limit=limit,
        allowed_project_ids=allowed,
    )
