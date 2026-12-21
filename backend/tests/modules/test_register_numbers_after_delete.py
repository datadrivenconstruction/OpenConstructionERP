# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A deleted record never gives its successor a number that is already taken.

Variation requests, variation orders, notices, payment applications and
extension-of-time claims were numbered "rows so far plus one". Deleting any
record but the last made the next number collide with one in use: for the
variation registers, whose codes are unique per project, every create after
that failed with an integrity error; for payment applications two claims on
the same contract carried the same application number.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException

from app.core.sequence_codes import next_sequence_code
from app.modules.contracts.models import Contract
from app.modules.contracts.schemas import EOTClaimCreate, ProgressClaimCreate
from app.modules.contracts.service import ContractsService
from app.modules.projects.models import Project
from app.modules.users.models import User
from app.modules.variations.schemas import NoticeCreate, VariationRequestCreate
from app.modules.variations.service import VariationsService
from tests._pg import transactional_session

OWNER_ID = uuid.uuid4()


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        s.add(User(id=OWNER_ID, email=f"seq-{uuid.uuid4().hex[:8]}@test.io", hashed_password="x"))
        await s.flush()
        yield s


async def _project(s) -> Project:
    project = Project(id=uuid.uuid4(), name="Numbers", owner_id=OWNER_ID, currency="EUR", country_code="DE")
    s.add(project)
    await s.flush()
    return project


async def _contract(s) -> Contract:
    project = await _project(s)
    contract = Contract(
        id=uuid.uuid4(),
        code=f"C-{uuid.uuid4().hex[:8]}",
        title="Shell and core",
        project_id=project.id,
        currency="EUR",
        total_value=Decimal("100000"),
        retention_percent=Decimal("5"),
        status="active",
    )
    s.add(contract)
    await s.flush()
    return contract


def test_next_code_is_one_past_the_highest_in_use() -> None:
    assert next_sequence_code("VR-", ["VR-0001", "VR-0003"], width=4, floor=2) == "VR-0004"
    assert next_sequence_code("VR-", [], width=4) == "VR-0001"
    # Codes in another shape do not move the sequence; the count still floors it.
    assert next_sequence_code("PC-", ["1", "Interim A", None], width=4, floor=3) == "PC-0004"


@pytest.mark.asyncio
async def test_variation_request_after_deleting_an_earlier_one(session) -> None:
    project = await _project(session)
    svc = VariationsService(session)
    made = [await svc.create_request(VariationRequestCreate(project_id=project.id, title=f"R{i}")) for i in range(3)]
    assert [vr.code for vr in made] == ["VR-0001", "VR-0002", "VR-0003"]

    await svc.delete_request(made[1].id)
    await session.flush()
    fresh = await svc.create_request(VariationRequestCreate(project_id=project.id, title="R4"))
    await session.flush()

    assert fresh.code == "VR-0004"


@pytest.mark.asyncio
async def test_notice_after_deleting_an_earlier_one(session) -> None:
    project = await _project(session)
    svc = VariationsService(session)
    made = [await svc.create_notice(NoticeCreate(project_id=project.id, title=f"N{i}")) for i in range(3)]
    await svc.notice_repo.delete(made[0].id)
    await session.flush()

    fresh = await svc.create_notice(NoticeCreate(project_id=project.id, title="N4"))
    await session.flush()

    assert fresh.code == "NOT-0004"


@pytest.mark.asyncio
async def test_payment_application_number_is_not_reused(session) -> None:
    contract = await _contract(session)
    svc = ContractsService(session)
    made = [await svc.create_progress_claim(ProgressClaimCreate(contract_id=contract.id)) for _ in range(3)]
    assert [c.claim_number for c in made] == ["PC-0001", "PC-0002", "PC-0003"]

    await svc.delete_progress_claim(made[1].id)
    await session.flush()
    fresh = await svc.create_progress_claim(ProgressClaimCreate(contract_id=contract.id))

    assert fresh.claim_number == "PC-0004"


@pytest.mark.asyncio
async def test_eot_number_is_not_reused(session) -> None:
    contract = await _contract(session)
    svc = ContractsService(session)
    made = [
        await svc.create_eot_claim(EOTClaimCreate(contract_id=contract.id, days_claimed=5, cause_category="weather"))
        for _ in range(2)
    ]
    await svc.delete_eot_claim(made[0].id)
    await session.flush()

    fresh = await svc.create_eot_claim(
        EOTClaimCreate(contract_id=contract.id, days_claimed=3, cause_category="weather")
    )

    assert fresh.eot_number == "EOT-0003"


@pytest.mark.asyncio
async def test_a_typed_claim_number_already_on_the_contract_is_refused(session) -> None:
    contract = await _contract(session)
    svc = ContractsService(session)
    first = await svc.create_progress_claim(ProgressClaimCreate(contract_id=contract.id, claim_number="IPC 7"))
    second = await svc.create_progress_claim(ProgressClaimCreate(contract_id=contract.id))

    with pytest.raises(HTTPException) as exc:
        await svc.create_progress_claim(ProgressClaimCreate(contract_id=contract.id, claim_number=" ipc 7 "))
    assert exc.value.status_code == 409
    assert exc.value.detail["error"] == "claim_number_taken"
    with pytest.raises(HTTPException) as renamed:
        await svc.update_progress_claim_fields(second, {"claim_number": "IPC 7"})
    assert renamed.value.status_code == 409

    # Saving a claim under its own number is not a clash.
    await svc.update_progress_claim_fields(first, {"claim_number": "IPC 7"})
    other = await _contract(session)
    elsewhere = await svc.create_progress_claim(ProgressClaimCreate(contract_id=other.id, claim_number="IPC 7"))
    assert elsewhere.claim_number == "IPC 7"
