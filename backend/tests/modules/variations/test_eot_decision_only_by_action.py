# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The days granted on an extension of time claim are set by the decision, not by an edit.

Granting needs ``variations.decide_claim``; the edit route needs only
``variations.update`` and took ``granted_days``, ``decision_at`` and
``decision_notes``. A contractor could write 30 granted days onto their own
submitted claim, and a reviewer who then granted it without retyping the days
recorded the contractor's figure as the decision.
"""

from __future__ import annotations

import uuid
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.modules.variations.schemas import ExtensionOfTimeClaimCreate, ExtensionOfTimeClaimUpdate
from tests.unit.test_variations import _make_service

PROJECT_ID = uuid.UUID("00000000-0000-0000-0000-00000000da02")
PUBLISH = "app.modules.variations.service.event_bus.publish_detached"


async def _submitted_eot(svc):
    with patch(PUBLISH):
        claim = await svc.submit_eot_claim(
            ExtensionOfTimeClaimCreate(project_id=PROJECT_ID, description="Flooded access road", requested_days=20),
        )
        await svc.transition_eot(claim.id, "submitted")
    return claim


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fields",
    [{"granted_days": 30}, {"decision_at": "2026-12-01T00:00:00Z"}, {"decision_notes": "Agreed on site"}],
)
async def test_an_edit_cannot_write_the_decision(fields) -> None:
    svc = _make_service()
    claim = await _submitted_eot(svc)
    with pytest.raises(HTTPException) as exc:
        await svc.update_eot_claim(claim.id, ExtensionOfTimeClaimUpdate(**fields))
    assert exc.value.status_code == 422
    assert claim.granted_days in (None, 0)
    assert claim.status == "submitted"


@pytest.mark.asyncio
async def test_the_grant_records_the_days_and_the_edit_keeps_working() -> None:
    svc = _make_service()
    claim = await _submitted_eot(svc)
    await svc.update_eot_claim(claim.id, ExtensionOfTimeClaimUpdate(requested_days=22, description="Updated log"))
    assert claim.requested_days == 22
    with patch(PUBLISH):
        await svc.transition_eot(claim.id, "granted", granted_days=15)
    assert claim.granted_days == 15
