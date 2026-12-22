# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠US regional pack API routes.

Endpoints:
    GET /config  - Return the full US regional configuration
"""

import logging

from fastapi import APIRouter, Depends

from app.dependencies import get_current_user_id
from app.modules.us_pack.config import PACK_CONFIG

router = APIRouter(dependencies=[Depends(get_current_user_id)])
logger = logging.getLogger(__name__)


@router.get("/config/")
async def get_config() -> dict:
    """Return the US regional pack configuration."""
    return PACK_CONFIG


@router.get("/lien-waiver-states/")
async def lien_waiver_states() -> dict:
    """States whose statute prescribes the lien-waiver form, with the form sections."""
    from app.modules.us_pack import lien_waivers

    return {"states": {code: lien_waivers.describe(f"US-{code}") for code in sorted(lien_waivers.STATE_RULES)}}
