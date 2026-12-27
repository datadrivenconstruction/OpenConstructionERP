# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A payment application end to end: stored materials, certification, changes, parties.

Run on PostgreSQL through the endpoints and the service the screens call, and
checked down to the invoice a certified claim raises.
"""

from __future__ import annotations

import io
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from openpyxl import load_workbook
from pydantic import ValidationError

from app.modules.changeorders.models import ChangeOrder
from app.modules.contracts.models import Contract, ContractLine, ContractParty
from app.modules.contracts.router import create_claim_line, export_form_application_xlsx, update_claim_line
from app.modules.contracts.schemas import (
    PaymentApplicationResponse,
    ProgressClaimLineCreate,
    ProgressClaimLineUpdate,
)
from app.modules.contracts.service import ContractsService
from app.modules.contracts.validators import register_contracts_validation_rules
from app.modules.finance.service import FinanceService
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio

D = Decimal
PERIODS = [("2026-03-01", "2026-03-31"), ("2026-04-01", "2026-04-30"), ("2026-05-01", "2026-05-31")]


@pytest.fixture(autouse=True)
def _rules() -> None:
    register_contracts_validation_rules()


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        yield s


async def _job(session, *, contract_type: str = "lump_sum", metadata: dict | None = None):
    owner = User(
        id=uuid.uuid4(), email=f"pa-{uuid.uuid4().hex[:8]}@test.io", hashed_password="x", full_name="Ada Field"
    )
    session.add(owner)
    await session.flush()
    project = Project(
        id=uuid.uuid4(),
        name="Riverside School",
        owner_id=owner.id,
        currency="USD",
        country_code="US",
        address={"street": "12 Main St", "city": "Dayton"},
    )
    session.add(project)
    await session.flush()
    contract = Contract(
        id=uuid.uuid4(),
        code=f"C-{uuid.uuid4().hex[:8]}",
        title="Main works",
        project_id=project.id,
        contract_type=contract_type,
        currency="USD",
        total_value=D("100000"),
        original_contract_value=D("100000"),
        retention_percent=D("10"),
        status="active",
        signed_at="2026-02-10",
        metadata_=metadata or {},
    )
    session.add(contract)
    await session.flush()
    lines = []
    for index, (code, value) in enumerate([("A", "60000"), ("B", "40000")]):
        line = ContractLine(
            id=uuid.uuid4(),
            contract_id=contract.id,
            code=code,
            description=f"Line {code}",
            quantity=D("1"),
            unit_rate=D(value),
            total_value=D(value),
            order_index=index,
        )
        session.add(line)
        lines.append(line)
    await session.flush()
    return SimpleNamespace(owner=owner, project=project, contract=contract, a=lines[0], b=lines[1])


async def _claim(session, job, month: int):
    start, end = PERIODS[month - 1]
    return await ContractsService(session).create_progress_claim(
        SimpleNamespace(
            contract_id=job.contract.id,
            claim_number=f"PC-{month}",
            period_start=start,
            period_end=end,
            claim_date=end,
            currency="USD",
            metadata={},
        )
    )


async def _line(session, job, claim, line, value: str, stored: str = "0"):
    return await create_claim_line(
        ProgressClaimLineCreate(
            progress_claim_id=claim.id,
            contract_line_id=line.id,
            period_completed_value=D(value),
            materials_stored_value=D(stored),
        ),
        session,
        str(job.owner.id),
    )


async def _certify(session, job, claim):
    svc = ContractsService(session)
    for target in ("submitted", "approved", "certified"):
        claim = await svc.transition_claim(claim.id, target, str(job.owner.id), valuation_basis="submitted_quantities")
    return claim


async def _form(session, claim):
    app = await ContractsService(session).build_form_application("aia-application", claim.id, locale="en")
    PaymentApplicationResponse.model_validate(app)
    return app


async def test_stored_materials_patched_onto_a_line_reach_every_figure(session) -> None:
    job = await _job(session)
    claim = await _claim(session, job, 1)
    line = await _line(session, job, claim, job.a, "20000")
    saved = await update_claim_line(
        line.id, ProgressClaimLineUpdate(materials_stored_value=D("5000")), session, str(job.owner.id)
    )
    assert saved.materials_stored_value == D("5000")
    assert saved.period_completed_value == D("20000")

    app = await _form(session, claim)
    row, summary = app["lines"][0], app["summary"]
    assert (row["materials_stored"], row["total_completed_stored"], row["balance_to_finish"]) == (
        D("5000.00"),
        D("25000.00"),
        D("35000.00"),
    )
    assert summary["total_completed_stored"] == D("25000.00")
    assert summary["retainage"] == D("2500.00")
    assert (summary["retainage_completed_work"], summary["retainage_stored_materials"]) == (D("2000.00"), D("500.00"))
    assert summary["current_payment_due"] == D("22500.00")
    await session.refresh(claim)
    assert (claim.gross_amount, claim.net_due) == (D("20000"), D("22500"))


async def test_stored_materials_may_not_be_negative() -> None:
    with pytest.raises(ValidationError):
        ProgressClaimLineUpdate(materials_stored_value=D("-1"))
    with pytest.raises(ValidationError):
        ProgressClaimLineCreate(
            progress_claim_id=uuid.uuid4(), contract_line_id=uuid.uuid4(), materials_stored_value=D("-1")
        )


async def test_work_and_stored_materials_past_the_scheduled_value_are_reported(session) -> None:
    """The line saves, so it can be corrected, and the claim says what is wrong until it is."""
    job = await _job(session)
    claim = await _claim(session, job, 1)
    await _line(session, job, claim, job.a, "58000", "2000.02")
    report = await ContractsService(session).validate_claim(claim.id)
    assert [r["rule_id"] for r in report["errors"]] == ["pay_application.line_overbilled"], report


async def test_a_cost_claim_refuses_stored_materials_it_would_not_pay(session) -> None:
    job = await _job(session, contract_type="cost_plus")
    claim = await _claim(session, job, 1)
    with pytest.raises(HTTPException) as refused:
        await _line(session, job, claim, job.a, "1000", "500")
    assert refused.value.status_code == 422


async def test_the_invoice_asks_for_what_was_certified_stored_materials_included(session) -> None:
    """March stores 5,000; April builds them in, so its invoice does not bill them twice."""
    job = await _job(session)
    march = await _claim(session, job, 1)
    await _line(session, job, march, job.a, "20000", "5000")
    march = await _certify(session, job, march)
    april = await _claim(session, job, 2)
    await _line(session, job, april, job.a, "15000")
    april = await _certify(session, job, april)
    assert (march.net_due, april.net_due) == (D("22500"), D("9000"))

    finance = FinanceService(session)
    for claim, gross in ((march, D("25000")), (april, D("10000"))):
        invoice = await finance.create_receivable_from_claim(claim.id, actor_id=str(job.owner.id))
        assert D(str(invoice.amount_total)) == gross
        assert D(str(invoice.amount_total)) - D(str(invoice.retention_amount)) == claim.net_due
        assert sum(D(str(item.amount)) for item in invoice.line_items) == gross


async def test_previous_certificates_rebuilt_from_the_claims_keep_the_stored_materials(session) -> None:
    job = await _job(session)
    march = await _claim(session, job, 1)
    await _line(session, job, march, job.a, "20000", "5000")
    march = await _certify(session, job, march)
    april = await _claim(session, job, 2)
    svc = ContractsService(session)
    assert await svc.previous_certificates(april) == (D("22500.0000"), "snapshot")
    march.completed_stored_to_date = None
    await session.flush()
    assert await svc.previous_certificates(april) == (D("22500.0000"), "reconstructed")


async def test_a_certified_claim_states_who_certified_how_much_and_when(session) -> None:
    job = await _job(session)
    claim = await _claim(session, job, 1)
    await _line(session, job, claim, job.a, "20000")
    before = (await _form(session, claim))["certification"]
    assert (before["certified_by"], before["certified_at"], before["certified_amount"]) == (None, None, None)

    claim = await _certify(session, job, claim)
    cert = (await _form(session, claim))["certification"]
    assert cert["certified_by"] == "Ada Field"
    assert len(cert["certified_at"]) == 10
    assert D(cert["certified_amount"]) == claim.net_due == D("18000")

    # A claim certified before the amount was recorded certified its net due.
    claim.metadata_ = {k: v for k, v in claim.metadata_.items() if k != "certified_amount"}
    await session.flush()
    assert D((await _form(session, claim))["certification"]["certified_amount"]) == D("18000")


async def test_a_metadata_write_cannot_restate_the_certificate(session) -> None:
    job = await _job(session)
    claim = await _claim(session, job, 1)
    await _line(session, job, claim, job.a, "20000")
    svc = ContractsService(session)
    await svc.update_progress_claim_fields(claim, {"metadata_": {**claim.metadata_, "certified_amount": "1"}})
    assert "certified_amount" not in claim.metadata_
    claim = await _certify(session, job, claim)
    await svc.update_progress_claim_fields(claim, {"metadata_": {**claim.metadata_, "certified_amount": "1"}})
    assert D(claim.metadata_["certified_amount"]) == D("18000")


async def test_the_parties_come_from_the_contract_and_a_missing_one_stays_blank(session) -> None:
    job = await _job(session)
    for role, name in (("employer", "Dayton Schools"), ("contractor", "Field Builders")):
        session.add(ContractParty(id=uuid.uuid4(), contract_id=job.contract.id, party_role=role, display_name=name))
    await session.flush()
    claim = await _claim(session, job, 1)
    document = (await _form(session, claim))["document"]
    assert document["country_code"] == "US"
    assert document["project_name"] == "Riverside School"
    assert document["project_address"] == "12 Main St, Dayton"
    assert (document["owner"], document["contractor"], document["architect"]) == (
        "Dayton Schools",
        "Field Builders",
        "",
    )
    assert document["contract_date"] == "2026-02-10"


async def test_the_change_summary_dates_every_change_and_adds_up_to_line_2(session) -> None:
    job = await _job(session)
    ids = []
    for code, amount, approved in (
        ("CO-1", "5000", "2026-03-10T09:00:00+00:00"),
        ("CO-2", "-1200", "2026-04-12T09:00:00+00:00"),
        ("CO-3", "800", "2026-04-30T18:00:00+00:00"),
        ("CO-4", "300", "2026-05-02T09:00:00+00:00"),
    ):
        order = ChangeOrder(
            id=uuid.uuid4(),
            project_id=job.project.id,
            code=code,
            title=code,
            status="approved",
            approved_at=approved,
            cost_impact=D(amount),
            currency="USD",
        )
        session.add(order)
        ids.append(str(order.id))
    # 100 more than the four records account for.
    job.contract.metadata_ = {"change_order_ids": ids, "change_order_total": "5000"}
    job.contract.total_value = D("105000")
    await session.flush()
    april = await _claim(session, job, 2)
    app = await _form(session, april)
    changes = app["change_order_summary"]
    assert changes["previous"] == {"additions": D("5000.00"), "deductions": D("0")}
    assert changes["this_period"] == {"additions": D("800.00"), "deductions": D("1200.00")}
    assert changes["later"] == {"additions": D("300.00"), "deductions": D("0")}
    assert changes["undated"] == {"additions": D("100.00"), "deductions": D("0")}
    assert changes["net"] == app["summary"]["change_orders_net"] == D("5000.00")
    # The changes have no schedule line, and the sheet says so.
    assert app["summary"]["schedule_difference"] == D("-5000.00")


async def test_the_workbook_is_served_to_the_project_and_to_nobody_else(session) -> None:
    job = await _job(session)
    claim = await _claim(session, job, 1)
    await _line(session, job, claim, job.a, "20000", "5000")
    response = await export_form_application_xlsx(claim.id, "aia-application", session, str(job.owner.id))
    body = b"".join([chunk async for chunk in response.body_iterator])
    assert load_workbook(io.BytesIO(body))["Continuation"]["F5"].value == 5000
    assert "PC-1.xlsx" in response.headers["content-disposition"]

    with pytest.raises(HTTPException) as unknown:
        await export_form_application_xlsx(claim.id, "no-such-form", session, str(job.owner.id))
    assert unknown.value.status_code == 404

    stranger = User(id=uuid.uuid4(), email=f"pa-{uuid.uuid4().hex[:8]}@test.io", hashed_password="x")
    session.add(stranger)
    await session.flush()
    with pytest.raises(HTTPException) as refused:
        await export_form_application_xlsx(claim.id, "aia-application", session, str(stranger.id))
    assert refused.value.status_code in (403, 404)
