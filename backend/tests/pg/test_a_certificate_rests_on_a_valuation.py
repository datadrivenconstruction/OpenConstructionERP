# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A claim is certified on quantities somebody recorded, or on a choice somebody made.

A 10 x 6 000 line billed at 40 %: 4 units, 24 000. Certifying it used to raise
the invoice while its certified quantity still held the column default of zero.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select

from app.core.audit_log import ActivityLog
from app.modules.contracts import router
from app.modules.contracts.models import Contract, ContractLine, ProgressClaim, ProgressClaimLine
from app.modules.contracts.schemas import (
    AutoGenerateClaimRequest,
    ProgressClaimCertify,
    ProgressClaimLineQuantities,
)
from app.modules.contracts.service import ContractsService
from app.modules.contracts.validators import register_contracts_validation_rules
from app.modules.finance.service import FinanceService
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio

OWNER_ID = uuid.uuid4()
USER = str(OWNER_ID)


@pytest_asyncio.fixture
async def session():
    register_contracts_validation_rules()
    async with transactional_session() as s:
        s.add(User(id=OWNER_ID, email=f"cert-{uuid.uuid4().hex[:8]}@test.io", hashed_password="x", role="admin"))
        await s.flush()
        yield s


async def _approved(session) -> tuple[ProgressClaim, ProgressClaimLine]:
    project = Project(id=uuid.uuid4(), name="Works", owner_id=OWNER_ID, currency="EUR")
    session.add(project)
    await session.flush()
    contract = Contract(
        id=uuid.uuid4(),
        code=f"C-{uuid.uuid4().hex[:8]}",
        title="Main works",
        project_id=project.id,
        contract_type="lump_sum",
        currency="EUR",
        total_value=Decimal("60000"),
        original_contract_value=Decimal("60000"),
        retention_percent=Decimal("10"),
        status="active",
        terms={},
    )
    session.add(contract)
    await session.flush()
    sov = ContractLine(
        id=uuid.uuid4(),
        contract_id=contract.id,
        code="A-01",
        description="Slab",
        quantity=Decimal("10"),
        unit_rate=Decimal("6000"),
        total_value=Decimal("60000"),
        metadata_={},
    )
    claim = ProgressClaim(
        id=uuid.uuid4(),
        contract_id=contract.id,
        claim_number="PC-1",
        period_start="2026-03-01",
        period_end="2026-03-28",
        period_from=date(2026, 3, 1),
        period_to=date(2026, 3, 28),
        status="draft",
        currency="EUR",
    )
    session.add_all([sov, claim])
    await session.flush()
    svc = ContractsService(session)
    await svc.auto_generate_claim_lines(claim.id, AutoGenerateClaimRequest(completion={str(sov.id): Decimal("40")}))
    for target in ("submitted", "approved"):
        claim = await svc.transition_claim(claim.id, target, actor_id=USER)
    line = (
        await session.execute(select(ProgressClaimLine).where(ProgressClaimLine.progress_claim_id == claim.id))
    ).scalar_one()
    return claim, line


async def _refused(session, claim: ProgressClaim, basis: str = "lines") -> dict:
    with pytest.raises(HTTPException) as caught:
        await router.certify_claim(claim.id, session, USER, ProgressClaimCertify(valuation_basis=basis), None)
    assert caught.value.status_code == 422
    assert caught.value.detail["error"] == "certified_valuation_open"
    assert claim.status == "approved"
    return caught.value.detail


async def _record(session, line: ProgressClaimLine, **quantities: str):
    return await router.update_claim_line_quantities(
        line.id, ProgressClaimLineQuantities(**quantities), session, USER, None
    )


async def test_an_unvalued_claim_is_not_certified_and_names_the_way_on(session) -> None:
    claim, line = await _approved(session)
    with pytest.raises(HTTPException) as caught:
        await router.certify_claim(claim.id, session, USER, None, None)
    detail = caught.value.detail
    assert [(f["code"], f["line_ids"]) for f in detail["findings"]] == [("not_recorded", [str(line.id)])]
    assert "A-01" in detail["message"]
    assert detail["choices"] == ["submitted_quantities", "amount"]
    assert claim.status == "approved"


async def test_accepting_the_submitted_quantities_records_them_and_leaves_the_submission(session) -> None:
    claim, line = await _approved(session)
    submitted = (line.period_completed_qty, line.period_completed_value, claim.gross_amount, claim.net_due)
    done = await router.certify_claim(
        claim.id, session, USER, ProgressClaimCertify(valuation_basis="submitted_quantities"), None
    )
    await session.refresh(line)
    await session.refresh(claim)
    assert done.status == "certified"
    assert claim.metadata_["certified_basis"] == "submitted_quantities"
    assert (line.certified_qty, line.certified_recorded) == (Decimal("4"), True)
    assert (line.period_completed_qty, line.period_completed_value, claim.gross_amount, claim.net_due) == submitted

    note = (
        await session.execute(select(ActivityLog).where(ActivityLog.action == "certified_valuation_accepted"))
    ).scalar_one()
    assert (note.entity_id, note.metadata_["quantities"]) == (str(claim.id), {str(line.id): "4.0000"})

    invoice = await FinanceService(session).create_receivable_from_claim(claim.id)
    assert Decimal(invoice.amount_subtotal) == line.certified_qty * Decimal("6000") == Decimal("24000")


async def test_an_explicit_zero_is_not_a_gap_to_fill(session) -> None:
    claim, line = await _approved(session)
    assert line.certified_recorded is False
    saved = await _record(session, line, certified_qty="0")
    assert (saved.certified_recorded, saved.assessed_recorded) == (True, False)
    for basis, code in (
        ("lines", "reduction_reason_required"),
        ("submitted_quantities", "reduction_reason_required"),
        ("amount", "quantity_differs"),
    ):
        detail = await _refused(session, claim, basis)
        assert [f["code"] for f in detail["findings"]] == [code]


async def test_a_recorded_quantity_certifies_without_a_question(session) -> None:
    claim, line = await _approved(session)
    await _record(session, line, certified_qty="3")
    await _refused(session, claim)
    await _record(session, line, certified_qty="4")
    done = await router.certify_claim(claim.id, session, USER, None, None)
    assert done.status == "certified"
    assert claim.metadata_["certified_basis"] == "lines"


async def test_certifying_by_amount_leaves_the_quantities_unrecorded(session) -> None:
    claim, line = await _approved(session)
    done = await router.certify_claim(claim.id, session, USER, ProgressClaimCertify(valuation_basis="amount"), None)
    await session.refresh(line)
    assert done.status == "certified"
    assert claim.metadata_["certified_basis"] == "amount"
    assert line.certified_recorded is False


async def test_a_claim_certified_before_the_rule_moves_on(session) -> None:
    claim, _line = await _approved(session)
    claim.status = "certified"
    await session.flush()
    paid = await ContractsService(session).transition_claim(claim.id, "paid", actor_id=USER)
    assert paid.status == "paid"
