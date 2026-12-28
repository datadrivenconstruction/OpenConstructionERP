# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The taxes a client accepted reach the invoices of the awarded contract, and nothing is issued unseen."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.modules.boq.models import Position
from app.modules.contracts.models import Contract, ContractLine, ProgressClaim, ProgressClaimLine
from app.modules.contracts.service import ContractsService
from app.modules.finance.service import FinanceService
from app.modules.offers.schemas import AcceptRequest, OfferUpdate, RefreshRequest
from app.modules.offers.service import OfferService
from tests.modules.doc_templates.test_doc_templates_api import db_session  # noqa: F401
from tests.modules.offers.test_an_offer_charges_several_named_taxes import _draft

D = Decimal


async def _awarded(session, offer) -> Contract:
    service = OfferService(session)
    offer.status = "sent"
    await session.flush()
    _, contract_id, _ = await service.accept(offer.id, AcceptRequest(), None)
    return await session.get(Contract, contract_id)


async def _invoice(session, contract: Contract):
    """The receivable of a claim that bills the whole contract."""
    line = (await session.execute(select(ContractLine).where(ContractLine.contract_id == contract.id))).scalar_one()
    claim = ProgressClaim(
        contract_id=contract.id, claim_number="PC-1", status="certified", currency=contract.currency,
        period_from=date(2026, 12, 1), period_to=date(2026, 12, 31), claim_date="2026-12-31",
        gross_amount=line.total_value, retention_amount=D(0), net_due=line.total_value,
    )  # fmt: skip
    session.add(claim)
    await session.flush()
    session.add(
        ProgressClaimLine(
            progress_claim_id=claim.id, contract_line_id=line.id, period_completed_qty=D(1),
            period_completed_value=line.total_value,
        )
    )  # fmt: skip
    await session.flush()
    return await FinanceService(session).create_receivable_from_claim(claim.id)


async def test_a_claim_invoice_charges_both_taxes_of_the_offer(db_session) -> None:  # noqa: F811
    _, _, offer = await _draft(db_session)
    contract = await _awarded(db_session, offer)
    invoice = await _invoice(db_session, contract)
    assert [(t["label"], t["rate"], t["tax"]) for t in invoice.tax_components] == [
        ("GST", "5", "421.26"),
        ("QST", "9.975", "840.42"),
    ]
    assert (D(invoice.amount_subtotal), D(invoice.tax_amount)) == (D("8425.28"), D("1261.68"))
    # The invoice asks for exactly what the client accepted.
    assert D(invoice.amount_total) == D(offer.metadata_["accepted_totals"]["gross"]) == D("9686.96")
    clone = await ContractsService(db_session).clone_contract(contract.id, new_code=f"C-{uuid.uuid4().hex[:8]}")
    assert clone.tax_components == contract.tax_components


async def test_a_single_tax_of_the_offer_is_the_vat_of_the_invoice_lines(db_session) -> None:  # noqa: F811
    _, _, offer = await _draft(db_session, default_vat_rate="5")
    contract = await _awarded(db_session, offer)
    assert [t["rate"] for t in contract.tax_components] == ["5"]
    invoice = await _invoice(db_session, contract)
    assert invoice.tax_components == []
    assert (D(invoice.tax_amount), D(invoice.amount_total)) == (D("421.26"), D("8846.54"))
    assert [D(i.vat_rate) for i in invoice.line_items] == [D("5")]


async def test_a_rate_the_contract_states_itself_replaces_a_single_tax(db_session) -> None:  # noqa: F811
    _, _, offer = await _draft(db_session, default_vat_rate="5")
    contract = await _awarded(db_session, offer)
    contract.metadata_ = {"einvoice": {"vat_rate": "13"}}
    await db_session.flush()
    assert D((await _invoice(db_session, contract)).tax_amount) == D("1095.29")


@pytest.mark.parametrize("tax_mode", ["exempt", None])
async def test_a_contract_without_taxes_bills_as_before(db_session, tax_mode: str | None) -> None:  # noqa: F811
    _, _, offer = await _draft(db_session)
    if tax_mode:
        offer = await OfferService(db_session).update(offer.id, OfferUpdate(tax_mode=tax_mode))
    contract = await _awarded(db_session, offer)
    if tax_mode is None:
        contract.tax_components = None
        await db_session.flush()
    assert contract.tax_components is None
    invoice = await _invoice(db_session, contract)
    assert invoice.tax_components == []
    assert (D(invoice.tax_amount), D(invoice.amount_total)) == (D(0), D("8425.28"))


async def test_an_estimate_changed_since_the_draft_was_priced_is_not_issued_unseen(db_session) -> None:  # noqa: F811
    _, boq, offer = await _draft(db_session)
    service = OfferService(db_session)
    row = (await db_session.execute(select(Position).where(Position.boq_id == boq.id))).scalar_one()
    row.unit_rate = row.total = "9000.00"
    await db_session.commit()
    with pytest.raises(HTTPException) as refused:
        await service.send(offer.id)
    assert (refused.value.status_code, refused.value.detail["error"]) == (409, "offer_boq_changed")
    assert (offer.status, offer.totals["net"]) == ("draft", "8425.28")
    # Once the new prices are on the draft it is held back only by what it lacks, not by the estimate.
    await service.refresh(offer.id, RefreshRequest(boq=True))
    with pytest.raises(HTTPException) as incomplete:
        await service.send(offer.id)
    assert incomplete.value.status_code == 422
    assert offer.totals["net"] == "9000.00"
