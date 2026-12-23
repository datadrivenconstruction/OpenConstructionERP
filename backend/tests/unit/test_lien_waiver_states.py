"""The waiver form is supplied by the user, and the release gate on pay-application payables.

The platform stores waivers; it offers no waiver wording, statute form or prefilled request
in any market. A waiver recorded earlier with a statute reference keeps it.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.contracts.service import ContractsService
from app.modules.subcontractors import router as subcontractors_router
from app.modules.subcontractors.schemas import LienWaiverFormFields
from app.modules.us_pack import router as us_pack_router
from tests._pg import transactional_session


def test_no_route_offers_waiver_wording_or_a_prefilled_request() -> None:
    app = FastAPI()
    app.include_router(subcontractors_router.router)
    app.include_router(us_pack_router.router)
    paths = list(app.openapi()["paths"])
    assert not [p for p in paths if "lien-waiver-request" in p or "lien-waiver-states" in p]
    assert "/payment-applications/{payment_id}/lien-waivers" in paths


class _ClaimRepo:
    def __init__(self, claim: SimpleNamespace) -> None:
        self.claim = claim

    async def get_by_id(self, _claim_id):
        return self.claim

    async def update_fields(self, _claim_id, **fields) -> None:
        for key, value in fields.items():
            setattr(self.claim, key, value)


class _Session:
    def __init__(self, country: str) -> None:
        self.row = SimpleNamespace(project_id=uuid.uuid4(), country_code=country, address=None)

    async def get(self, _model, _id):
        return self.row

    async def refresh(self, _obj) -> None:
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize(("country", "jurisdiction"), [("US", "CA"), ("DE", "BY")])
async def test_a_claim_waiver_gets_no_statute_form_and_older_ones_keep_theirs(country: str, jurisdiction: str) -> None:
    stored = {
        "waiver_type": "conditional_partial",
        "through_date": "2026-05-31",
        "amount": "100",
        "signed_by": "Old Signer",
        "statutory_form": {"citation": "kept as recorded", "template_id": "kept"},
    }
    claim = SimpleNamespace(contract_id=uuid.uuid4(), status="submitted", metadata_={"lien_waivers": [dict(stored)]})
    svc = ContractsService.__new__(ContractsService)
    svc.claim_repo = _ClaimRepo(claim)
    svc.session = _Session(country)
    record = await svc.attach_lien_waiver(
        uuid.uuid4(),
        {
            "waiver_type": "unconditional_partial",
            "through_date": "2026-06-30",
            "amount": Decimal("5000"),
            "signed_by": "Acme Trades",
            "jurisdiction": jurisdiction,
        },
    )
    assert "statutory_form" not in record
    assert record["jurisdiction"] == jurisdiction
    assert await svc.list_lien_waivers(uuid.uuid4()) == [stored, record]


def test_progress_spelling_is_accepted_and_stored_as_partial() -> None:
    assert LienWaiverFormFields(waiver_type="conditional_progress").waiver_type == "conditional_partial"
    with pytest.raises(ValueError):
        LienWaiverFormFields(waiver_type="progress_ish")


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _seed(session: AsyncSession, subdivision: str | None):
    from app.modules.projects.models import Project
    from app.modules.subcontractors.models import PaymentApplication, SubcontractAgreement, Subcontractor

    project = Project(name="Riverside", owner_id=uuid.uuid4(), subdivision_code=subdivision)
    sub = Subcontractor(legal_name="Acme Trades")
    session.add_all([project, sub])
    await session.flush()
    agreement = SubcontractAgreement(
        subcontractor_id=sub.id, project_id=project.id, title="Drywall", requires_lien_waiver=True, status="active"
    )
    session.add(agreement)
    await session.flush()
    payment = PaymentApplication(
        agreement_id=agreement.id, application_number="PA-001", net_amount=Decimal("5000"),
        period_end=date(2026, 6, 30), currency="USD", status="foreman_approved",
    )  # fmt: skip
    session.add(payment)
    await session.flush()
    return project, sub, payment


@pytest.mark.asyncio
@pytest.mark.parametrize("subdivision", ["US-CA", "DE-BY"])
async def test_release_check_names_the_subcontractor_to_upload_for(
    session: AsyncSession, subdivision: str, monkeypatch
) -> None:
    async def _allow(*_args) -> None:
        return None

    monkeypatch.setattr(subcontractors_router, "_verify_payment_application_project", _allow)
    _project, sub, payment = await _seed(session, subdivision)
    out = await subcontractors_router.payment_release_check(payment.id, "user", session, None)
    assert out.subcontractor_id == sub.id and out.blocked


@pytest.mark.asyncio
async def test_a_payable_cannot_be_released_around_a_withdrawn_waiver(session: AsyncSession) -> None:
    """Approve with a waiver on file, withdraw it, then try to pay the raised payable through finance."""
    from sqlalchemy import delete

    from app.modules.finance.models import Invoice
    from app.modules.finance.service import FinanceService
    from app.modules.subcontractors.models import LienWaiver

    project, sub, payment = await _seed(session, "US-CA")
    waiver = LienWaiver(
        subcontractor_id=sub.id, payment_application_id=payment.id, waiver_type="conditional_partial",
        document_url="uploads/w.pdf", amount=Decimal("5000"),
    )  # fmt: skip
    session.add(waiver)
    await session.flush()
    invoice = Invoice(
        project_id=project.id, invoice_direction="payable", invoice_number="SUB-1", invoice_date="2026-06-30",
        currency_code="USD", amount_subtotal=Decimal("5000"), tax_amount=Decimal("0"), amount_total=Decimal("5000"),
        status="approved",
        metadata_={"source": "subcontract_payment_application", "payment_application_id": str(payment.id)},
    )  # fmt: skip
    session.add(invoice)
    await session.flush()
    finance = FinanceService(session)
    await finance._check_payment_release(invoice)  # covered: no raise
    await session.execute(delete(LienWaiver).where(LienWaiver.id == waiver.id))
    await session.flush()
    with pytest.raises(HTTPException) as exc:
        await finance._check_payment_release(invoice)
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "missing_waiver"
