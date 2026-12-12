"""Progress suggestion end to end: work package -> SoV line -> BOQ position -> reading."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.modules.subcontractors.models import (
    PaymentApplication,
    PaymentApplicationLine,
    SubcontractAgreement,
    Subcontractor,
    WorkPackage,
)
from app.modules.subcontractors.service import SubcontractorService
from tests.modules.test_contracts_progress_bridge_db import (
    _make_boq_position,
    _make_contract,
    _make_entry,
    _make_line,
    _make_project,
    session,  # noqa: F401  (fixture)
)


@pytest.mark.asyncio
async def test_suggestion_uses_reading_as_of_and_prior_billing(session) -> None:  # noqa: F811
    project = await _make_project(session)
    position = await _make_boq_position(session, project)
    contract = await _make_contract(session, project)
    sov = await _make_line(session, contract, total_value="10000", boq_position_id=position.id)
    sub = Subcontractor(id=uuid.uuid4(), legal_name="Sub Ltd")
    session.add(sub)
    await session.flush()
    agreement = SubcontractAgreement(
        id=uuid.uuid4(), subcontractor_id=sub.id, project_id=project.id, title="A", currency="USD"
    )
    session.add(agreement)
    await session.flush()
    linked = WorkPackage(
        id=uuid.uuid4(), agreement_id=agreement.id, name="Slab", planned_value=Decimal("10000"), contract_line_id=sov.id
    )
    unlinked = WorkPackage(id=uuid.uuid4(), agreement_id=agreement.id, name="Misc", planned_value=Decimal("500"))
    session.add_all([linked, unlinked])
    await session.flush()
    now = datetime.now(UTC)
    await _make_entry(session, project, position, pct="30", period="W1", recorded_at=now - timedelta(days=10))
    await _make_entry(session, project, position, pct="60", period="W2", recorded_at=now)
    app = PaymentApplication(
        id=uuid.uuid4(),
        agreement_id=agreement.id,
        application_number="PA-1",
        currency="USD",
        status="submitted",
        submitted_at=now,
    )
    session.add(app)
    await session.flush()
    session.add(PaymentApplicationLine(payment_application_id=app.id, work_package_id=linked.id, claimed_amount=2000))
    await session.flush()

    svc = SubcontractorService(session)
    late = await svc.progress_suggestion(agreement.id)
    item = late["items"][0]
    assert item["percent"] == Decimal("60")
    assert item["suggested_amount"] == Decimal("4000.00")
    assert [s["reason"] for s in late["skipped"]] == ["no_sov_line"]

    early = await svc.progress_suggestion(agreement.id, as_of=(now - timedelta(days=5)).date())
    assert early["items"][0]["suggested_amount"] == Decimal("1000.00")
    assert isinstance(early["as_of"], date)
