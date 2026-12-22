"""State lien-waiver forms (us_pack) and the finance release gate on pay-application payables.

Pure tests cover the registry with two US states, a US state with no prescribed form and a
non-US project; the database tests cover the prepared request and the release gate.
"""

from __future__ import annotations

import json
import uuid
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.subcontractors.schemas import LienWaiverFormFields
from app.modules.subcontractors.service import SubcontractorService
from app.modules.us_pack import lien_waivers as lw
from tests._pg import transactional_session


def test_california_and_texas_prescribe_all_four_forms() -> None:
    ca = lw.describe("US-CA")
    assert ca["mandate"] == "statutory_form" and "8132" in {f["section"] for f in ca["forms"]}
    assert {f["waiver_type"]: f["section"] for f in ca["forms"]} == {
        "conditional_partial": "8132",
        "unconditional_partial": "8134",
        "conditional_final": "8136",
        "unconditional_final": "8138",
    }
    tx = lw.describe("US-TX")
    assert {f["section"] for f in tx["forms"]} == {"53.284(a)", "53.284(b)", "53.284(c)", "53.284(d)"}
    assert ca["statute_reference"] != tx["statute_reference"]


def test_a_state_with_conditional_forms_only_has_no_unconditional_form() -> None:
    assert lw.form_reference("GA", "conditional_partial") == "44-14-366(b)"
    assert lw.form_reference("GA", "unconditional_final") is None


def test_non_prescribing_and_non_us_projects_get_a_neutral_answer() -> None:
    for code in ("US-NY", "DE-BY", "GB-ENG", None, ""):
        d = lw.describe(code)
        assert d["mandate"] == "none" and d["forms"] == []
    assert lw.state_code("US-ca") == "CA" and lw.state_code("DE-BY") is None


def test_progress_spelling_is_accepted_and_stored_as_partial() -> None:
    assert lw.normalise_waiver_type("unconditional_progress") == "unconditional_partial"
    assert LienWaiverFormFields(waiver_type="conditional_progress").waiver_type == "conditional_partial"
    with pytest.raises(ValueError):
        LienWaiverFormFields(waiver_type="progress_ish")


def _req(code: str | None, wtype: str = "conditional_progress"):
    return lw.build_request(
        code, wtype, claimant="Acme Trades", owner="", project="Riverside", amount=Decimal("5000"),
        currency="USD", through_date=date(2026, 6, 30), payment_ref="PA-001",
    )  # fmt: skip


def test_request_names_the_state_form_and_flags_missing_wording(tmp_path, monkeypatch) -> None:
    ca = _req("US-CA")
    assert ca["form_section"] == "8132" and ca["waiver_type"] == "conditional_partial"
    assert ca["warnings"] == ["statutory_wording_not_loaded"] and ca["wording"] is None
    monkeypatch.setattr(lw, "_TEXT_DIR", tmp_path)
    (tmp_path / "CA.json").write_text(json.dumps({"conditional_partial": "STATUTORY TEXT"}), encoding="utf-8")
    loaded = _req("US-CA")
    assert loaded["wording"] == "STATUTORY TEXT" and loaded["warnings"] == []
    assert _req("US-TX", "unconditional_final")["form_section"] == "53.284(d)"


def test_request_outside_a_prescribing_state_is_the_neutral_waiver() -> None:
    for code in ("US-NY", "DE-BY"):
        r = _req(code)
        assert r["mandate"] == "none" and r["form_section"] is None and r["warnings"] == []
        assert r["fields"]["amount"] == "5000" and r["fields"]["through_date"] == "2026-06-30"
    assert _req("US-GA", "unconditional_partial")["warnings"] == ["state_has_no_form_for_this_type"]
    with pytest.raises(ValueError):
        _req("US-CA", "w9")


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
@pytest.mark.parametrize(
    ("subdivision", "section"), [("US-CA", "8132"), ("US-TX", "53.284(a)"), ("DE-BY", None), (None, None)]
)
async def test_request_is_prepared_from_the_pay_application_and_project_state(
    session: AsyncSession, subdivision: str | None, section: str | None
) -> None:
    _project, _sub, payment = await _seed(session, subdivision)
    out = await SubcontractorService(session).lien_waiver_request(payment.id, "conditional_progress")
    assert out["form_section"] == section
    assert out["fields"]["claimant"] == "Acme Trades" and out["fields"]["payment_reference"] == "PA-001"
    assert out["fields"]["through_date"] == "2026-06-30" and out["fields"]["project"] == "Riverside"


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
