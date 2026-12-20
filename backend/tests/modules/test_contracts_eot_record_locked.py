# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A decided or withdrawn extension-of-time claim is kept as decided.

The edit route took ``days_claimed`` on a claim that had already been granted,
so a claim decided at 10 of 20 days could be rewritten to claim 5, and the
delete route removed decided claims outright. A claim is now deletable only as
a draft and editable only until it is decided or withdrawn.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.modules.contracts.schemas import EOTClaimCreate, EOTClaimUpdate
from app.modules.contracts.service import ContractsService
from tests.modules.test_register_numbers_after_delete import _contract, session  # noqa: F401


@pytest.mark.asyncio
async def test_a_decided_eot_keeps_the_days_it_was_decided_on(session) -> None:
    contract = await _contract(session)
    svc = ContractsService(session)
    eot = await svc.create_eot_claim(EOTClaimCreate(contract_id=contract.id, days_claimed=20, cause_category="weather"))
    await svc.transition_eot_claim(eot.id, "submitted")
    await svc.decide_eot_claim(eot.id, "partially_granted", days_granted=10)

    with pytest.raises(HTTPException) as exc:
        await svc.update_eot_claim(eot.id, EOTClaimUpdate(days_claimed=5))
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as gone:
        await svc.delete_eot_claim(eot.id)
    assert gone.value.status_code == 409

    await session.refresh(eot)
    assert (eot.days_claimed, eot.days_granted) == (20, 10)


@pytest.mark.asyncio
async def test_a_submitted_eot_is_editable_but_not_deletable(session) -> None:
    contract = await _contract(session)
    svc = ContractsService(session)
    eot = await svc.create_eot_claim(EOTClaimCreate(contract_id=contract.id, days_claimed=8, cause_category="weather"))
    await svc.transition_eot_claim(eot.id, "submitted")

    updated = await svc.update_eot_claim(eot.id, EOTClaimUpdate(description="Rain log attached"))
    assert updated.description == "Rain log attached"
    with pytest.raises(HTTPException) as exc:
        await svc.delete_eot_claim(eot.id)
    assert exc.value.status_code == 409
    assert exc.value.detail["error"] == "not_draft_delete"
