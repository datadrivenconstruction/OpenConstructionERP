# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A price or tax change is previewed, separate taxes stay separate, and texts and schedules fit their market."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from app.modules.accounting_sync.service import _invoice_rate
from app.modules.boq.models import BOQMarkup, Position
from app.modules.offers import pack as pack_mod
from app.modules.offers import validators
from app.modules.offers.models import OfferTextBlock
from app.modules.offers.pricing import dec
from app.modules.offers.schemas import (
    ChangePreviewRequest,
    OfferCreate,
    OfferUpdate,
    RefreshRequest,
    ScheduleTemplateIn,
    SettingsUpdate,
)
from app.modules.offers.service import OfferService, address_lines
from tests.modules.doc_templates.test_doc_templates_api import db_session  # noqa: F401
from tests.modules.offers.test_an_offer_charges_several_named_taxes import GST_QST, _draft, _quebec_pdf


async def test_the_preview_names_the_totals_a_refresh_then_saves(db_session) -> None:  # noqa: F811
    _, boq, offer = await _draft(db_session)
    service = OfferService(db_session)
    line = (await db_session.execute(select(Position).where(Position.boq_id == boq.id))).scalar_one()
    line.unit_rate = line.total = "10000"
    await db_session.flush()

    preview = await service.preview_change(offer.id, ChangePreviewRequest())
    assert (preview.current["gross"], preview.changed["gross"]) == ("9686.96", "11497.50")
    assert (await service.get(offer.id)).totals["gross"] == "9686.96"

    assert (await service.refresh(offer.id, RefreshRequest(boq=True))).totals["gross"] == "11497.50"


async def test_the_preview_of_a_typed_tax_saves_nothing(db_session) -> None:  # noqa: F811
    _, _, offer = await _draft(db_session)
    typed = ChangePreviewRequest(tax_components=[{"code": "GST", "label": "GST", "rate": "5"}])
    preview = await OfferService(db_session).preview_change(offer.id, typed)
    assert (preview.changed["tax_total"], preview.changed["gross"]) == ("421.26", "8846.54")
    assert [t["label"] for t in offer.tax_components] == ["GST", "QST"]


async def test_an_unrelated_save_leaves_the_prices_of_a_stale_draft(db_session) -> None:  # noqa: F811
    _, boq, offer = await _draft(db_session)
    service = OfferService(db_session)
    line = (await db_session.execute(select(Position).where(Position.boq_id == boq.id))).scalar_one()
    line.unit_rate = line.total = "10000"
    await db_session.flush()

    saved = await service.update(offer.id, OfferUpdate(reference="PO 7"))
    assert (saved.reference, saved.totals["net"], saved.totals["gross"]) == ("PO 7", "8425.28", "9686.96")
    assert (await service.response(saved)).boq_changed

    typed = ChangePreviewRequest(tax_mode="exempt")
    preview = await service.preview_change(offer.id, typed)
    assert (preview.changed["net"], preview.changed["gross"]) == ("8425.28", "8425.28")
    switched = await service.update(offer.id, OfferUpdate(tax_mode="exempt"))
    assert (switched.totals["gross"], switched.lines[0]["total"]) == ("8425.28", "8425.28")


def _split_findings(rate: str, components: list, market: list) -> list:
    offer = {"status": "draft", "tax_mode": "standard", "tax_rate": rate, "tax_components": components}
    return validators._tax_split(offer, {}, {"market_taxes": market})


def test_one_rate_that_hides_two_taxes_is_pointed_out() -> None:
    (finding,) = _split_findings("14.975", [], GST_QST)
    assert finding[2] == {"taxes": GST_QST}
    assert not _split_findings("14.975", GST_QST, GST_QST)
    assert not _split_findings("5", [], GST_QST)
    assert not _split_findings("19", [], [])


async def test_a_tax_markup_never_reaches_the_rates_of_an_offer(db_session) -> None:  # noqa: F811
    _, boq, offer = await _draft(db_session)
    offer.markup_presentation = "spread"
    db_session.add(
        BOQMarkup(
            boq_id=boq.id, name="Sales tax", category="tax", markup_type="percentage", percentage="10",
            apply_to="direct_cost", is_active=True, sort_order=1, metadata_={"include_in_unit_rates": True},
        )
    )  # fmt: skip
    await db_session.flush()
    updated = await OfferService(db_session).refresh(offer.id, RefreshRequest(boq=True))
    assert (updated.totals["net"], updated.totals["gross"]) == ("8425.28", "9686.96")


def _block(language: str, body: str) -> OfferTextBlock:
    return OfferTextBlock(scope="company", kind="intro", language=language, name=body, body=body, is_default=True)


async def test_a_regional_text_comes_before_the_base_language(db_session) -> None:  # noqa: F811
    project, _, _ = await _draft(db_session)
    db_session.add_all([_block("fr", "France"), _block("fr-ca", "Canada")])
    await db_session.flush()
    service, pack = OfferService(db_session), pack_mod.pack_for("CA")
    assert (await service._pick_texts(project.id, pack, "fr-CA"))["intro"]["body"] == "Canada"
    assert (await service._pick_texts(project.id, pack, "fr"))["intro"]["body"] == "France"


def test_a_canadian_address_prints_its_province() -> None:
    address = {"street": "1 Main St", "city": "Laval", "state": "QC", "postcode": "H7A 0A1", "country": "CA"}
    lines = address_lines({"name": "Client", "billing_address": address}, home_country="CA")
    assert lines == ["Client", "1 Main St", "Laval QC H7A 0A1"]


def test_french_canada_has_its_own_schedule_headings() -> None:
    labels = pack_mod.pack_for("CA")["labels"]
    assert (labels["fr-CA"]["offer_instalment"], labels["fr-CA"]["offer_due"]) == ("Versement", "Échéance")


@pytest.mark.parametrize(
    ("subtotal", "tax", "rate"),
    [("8425.28", "1261.69", "14.975"), ("1000", "190", "19.00"), ("100.03", "19.01", "19.00"), ("0", "0", "0")],
)
def test_an_exported_rate_gives_back_the_tax_of_the_invoice(subtotal: str, tax: str, rate: str) -> None:
    invoice = SimpleNamespace(tax_amount=tax, tax_components=None)
    assert _invoice_rate(invoice, dec(subtotal)) == dec(rate)


def test_named_taxes_export_their_combined_rate() -> None:
    invoice = SimpleNamespace(tax_amount="1261.68", tax_components=GST_QST)
    assert _invoice_rate(invoice, dec("8425.28")) == dec("14.975")


def _amounts(currency: str = "CAD") -> dict:
    return {
        "name": "Fixed deposit",
        "currency": currency,
        "rows": [
            {"code": "1", "name": "Deposit", "kind": "deposit", "basis": "value", "value": "1000"},
            {"code": "2", "name": "Balance", "kind": "final"},
        ],
    }


def test_a_template_with_amounts_needs_their_currency() -> None:
    assert ScheduleTemplateIn(**_amounts()).currency == "CAD"
    with pytest.raises(ValidationError):
        ScheduleTemplateIn(**_amounts(""))


async def test_a_project_starts_its_offers_with_its_own_schedule(db_session) -> None:  # noqa: F811
    project, boq, first = await _draft(db_session)
    service = OfferService(db_session)
    await service.update_settings(SettingsUpdate(schedule_templates=[ScheduleTemplateIn(**_amounts())]))
    with pytest.raises(HTTPException):
        await service.set_project_schedule(project.id, "Unknown")
    await service.set_project_schedule(project.id, "Fixed deposit")
    offer = await service.create(OfferCreate(project_id=project.id, boq_id=boq.id), str(uuid.uuid4()))
    assert [dec(r["value"]) for r in offer.instalments] == [dec("1000"), dec("7425.28")]
    # Amounts in another currency mean nothing here, so such a template is not used.
    assert service._template_rows(await service.settings(), "Fixed deposit", currency="EUR") == []
    # An amount stays fixed when the net changes, and the last instalment takes the difference.
    line = (await db_session.execute(select(Position).where(Position.boq_id == boq.id))).scalar_one()
    line.unit_rate = line.total = "9000"
    await db_session.flush()
    updated = await service.refresh(offer.id, RefreshRequest(boq=True))
    assert [dec(r["value"]) for r in updated.instalments] == [dec("1000"), dec("8000")]
    assert first.id != offer.id


def test_the_offer_prints_the_registration_number_beside_its_tax(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.company_profile import write_company_profile

    monkeypatch.setenv("OE_DATA_DIR", str(tmp_path))
    assert "(111)" not in _quebec_pdf("en", pack_mod.pack_for("CA", "CA-QC"))
    write_company_profile({"legal_name": "Builder", "tax_registrations": "GST 111\nQST 222"})
    text = _quebec_pdf("en", pack_mod.pack_for("CA", "CA-QC"))
    assert "(111)" in text
    assert "(222)" in text
