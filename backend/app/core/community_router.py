"""In-app Community drawer API.

GET /api/v1/community/feed/ - any signed-in user. ERP topics from the public
                              community feed, cached on the server for ten
                              minutes (see :mod:`app.core.community_feed`).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.core.community_feed import get_feed
from app.dependencies import get_current_user_payload

router = APIRouter(prefix="/community", tags=["Community"])


@router.get("/feed/", dependencies=[Depends(get_current_user_payload)])
async def community_feed() -> dict[str, Any]:
    """Ideas, questions and shipped topics for the ERP; never raises on network failure."""
    return await get_feed()
