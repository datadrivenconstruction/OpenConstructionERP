# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Several named taxes on an offer, drafts that follow the project, and the Canadian French document.

Worked example: 8,425.28 with GST 5 % and QST 9.975 % is 421.26 + 840.42, total 9,686.96, while one
rate of 14.975 % stays 1,261.69 and 9,686.97 as it always was.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.boq.models import BOQ, Position
from app.modules.i18n_foundation.project_taxes import market_tax_components, project_tax_components
from app.modules.i18n_foundation.seed import _seed_tax_configurations
from app.modules.offers import pack as pack_mod
from app.modules.offers import pdf as offer_pdf
from app.modules.offers import pricing, validators
from app.modules.offers.models import OfferTextBlock
from app.modules.offers.schemas import OfferCreate, OfferUpdate, RefreshRequest, ScheduleTemplateIn, SettingsUpdate
from app.modules.offers.service import OfferService
from tests.modules.doc_templates.test_doc_templates_api import _user, db_session  # noqa: F401
from tests.modules.doc_templates.test_doc_templates_offer import _project
from tests.modules.offers.fixtures import _item
from tests.modules.offers.test_the_offer_pdf_reads_cleanly import _data, _pages

GST_QST = [{"code": "GST", "label": "GST", "rate": "5"}, {"code": "QST_QC", "label": "QST", "rate": "9.975"}]
WORKS = [_item("1", "Works", "1", "8425.28")]


async def _quebec(session, **extra):
    """A Quebec project with one bill of 8,425.28."""
    await _seed_tax_configurations(session)
    user = await _user(session)
    project = await _project(session, user.id)
    project.country_code, project.subdivision_code = "CA", "CA-QC"
    project.locale, project.currency = "en", "CAD"
    for key, value in extra.items():
        setattr(project, key, value)
    boq = BOQ(project_id=project.id, name="Bill")
    session.add(boq)
    await session.flush()
    session.add(
        Position(
            boq_id=boq.id, ordinal="1", description="Works", unit="LS", quantity="1", unit_rate="8425.28",
            total="8425.28", sort_order=1,
        )
    )  # fmt: skip
    await session.commit()
    return user, project, boq


async def _draft(session, **extra):
    user, project, boq = await _quebec(session, **extra)
    offer = await OfferService(session).create(OfferCreate(project_id=project.id, boq_id=boq.id), str(user.id))
    return project, boq, offer


def test_each_tax_is_charged_on_the_net_and_rounded_alone() -> None:
    totals = pricing.compose(WORKS, currency="CAD", tax_components=GST_QST)["totals"]
    assert [(g["label"], g["tax"]) for g in totals["tax_groups"]] == [("GST", "421.26"), ("QST", "840.42")]
    assert (totals["tax_total"], totals["gross"]) == ("1261.68", "9686.96")


def test_one_rate_keeps_its_total() -> None:
    totals = pricing.compose(WORKS, currency="CAD", tax_rate=Decimal("14.975"))["totals"]
    assert (totals["tax_total"], totals["gross"]) == ("1261.69", "9686.97")


@pytest.mark.parametrize(
    ("place", "expected"),
    [
        ("CA-QC", [("GST", "5"), ("QST", "9.975")]),
        ("CA-ON", [("HST", "13")]),
        ("CA-AB", [("GST", "5")]),
    ],
)
async def test_a_province_brings_its_own_taxes(db_session, place: str, expected: list) -> None:
    await _seed_tax_configurations(db_session)
    found = await market_tax_components(db_session, "CA", place, on=date(2026, 12, 1), locale="en")
    assert [(t["label"], t["rate"]) for t in found] == expected


async def test_a_market_without_named_taxes_and_a_project_rate_stay_single(db_session) -> None:
    await _seed_tax_configurations(db_session)
    assert await market_tax_components(db_session, "DE", None, on=date(2026, 12, 1), locale="de") == []
    project = await _project(db_session, (await _user(db_session)).id)
    project.country_code, project.subdivision_code, project.default_vat_rate = "CA", "CA-QC", "14.975"
    assert await project_tax_components(db_session, project, on=date(2026, 12, 1), locale="en") == [
        {"code": "", "label": "", "rate": "14.975"}
    ]


async def test_a_quebec_draft_starts_with_both_taxes_and_renames_them_with_the_language(db_session) -> None:
    _, _, offer = await _draft(db_session)
    assert [t["label"] for t in offer.tax_components] == ["GST", "QST"]
    assert offer.totals["gross"] == "9686.96"
    offer = await OfferService(db_session).update(offer.id, OfferUpdate(locale="fr-CA"))
    assert [t["label"] for t in offer.tax_components] == ["TPS", "TVQ"]
    assert offer.title == "Soumission"
    assert offer.totals["gross"] == "9686.96"


async def test_the_draft_tax_can_be_edited_and_an_issued_one_cannot(db_session) -> None:
    _, _, offer = await _draft(db_session)
    service = OfferService(db_session)
    offer = await service.update(offer.id, OfferUpdate(tax_rate="5"))
    assert offer.tax_components == []
    assert offer.totals["gross"] == "8846.54"
    offer.status = "sent"
    await db_session.flush()
    for call in (
        service.update(offer.id, OfferUpdate(tax_components=GST_QST)),
        service.refresh(offer.id, RefreshRequest(boq=True, taxes="apply")),
        service.reload_texts(offer.id),
    ):
        with pytest.raises(HTTPException) as refused:
            await call
        assert refused.value.status_code == 409
    assert offer.totals["gross"] == "8846.54"


async def test_a_draft_says_when_the_project_tax_moved_and_takes_it_over_on_request(db_session) -> None:
    project, _, offer = await _draft(db_session, default_vat_rate="5")
    service = OfferService(db_session)
    assert not (await service.response(offer)).tax_changed
    project.default_vat_rate = "7"
    await db_session.flush()
    seen = await service.response(offer)
    assert seen.tax_changed
    assert offer.tax_rate == "5"
    kept = await service.refresh(offer.id, RefreshRequest(taxes="keep"))
    assert not (await service.response(kept)).tax_changed
    assert kept.tax_rate == "5"
    project.default_vat_rate = "8"
    await db_session.flush()
    applied = await service.refresh(offer.id, RefreshRequest(taxes="apply"))
    assert applied.tax_rate == "8"
    assert applied.totals["tax_total"] == "674.02"
    assert not (await service.response(applied)).tax_changed


async def test_a_draft_says_when_the_bill_changed(db_session) -> None:
    from sqlalchemy import select

    _, boq, offer = await _draft(db_session)
    service = OfferService(db_session)
    assert not (await service.response(offer)).boq_changed
    row = (await db_session.execute(select(Position).where(Position.boq_id == boq.id))).scalar_one()
    row.unit_rate = row.total = "1000.00"
    await db_session.commit()
    assert (await service.response(offer)).boq_changed
    assert offer.totals["net"] == "8425.28"
    fresh = await service.refresh(offer.id, RefreshRequest(boq=True))
    assert fresh.totals["net"] == "1000.00"
    assert not (await service.response(fresh)).boq_changed


async def test_reloading_the_defaults_replaces_edited_texts(db_session) -> None:
    db_session.add(OfferTextBlock(kind="intro", language="en", body="Company hello", is_default=True, scope="company"))
    _, _, offer = await _draft(db_session)
    offer.texts = {**offer.texts, "intro": {"source": "offer", "body": "Mine", "block_id": None}}
    offer.title = "My title"
    await db_session.flush()
    offer = await OfferService(db_session).reload_texts(offer.id)
    assert offer.texts["intro"]["body"] == "Company hello"
    assert offer.title == pack_mod.title_for(pack_mod.pack_for("CA", "CA-QC"), "en")


def _template(*percents: str) -> dict:
    return {
        "name": "Thirds",
        "rows": [
            {"code": str(i), "name": f"Part {i}", "percent": p, "names": {"en": f"Part {i}", "fr": f"Partie {i}"}}
            for i, p in enumerate(percents, 1)
        ],
    }


def test_a_schedule_template_adds_up_to_one_hundred() -> None:
    assert ScheduleTemplateIn(**_template("30", "70")).rows[0].basis == "percent"
    for bad in (("30", "60"), ("0", "100")):
        with pytest.raises(ValidationError):
            ScheduleTemplateIn(**_template(*bad))


async def test_a_company_schedule_is_used_in_the_document_language(db_session) -> None:
    await OfferService(db_session).update_settings(
        SettingsUpdate(schedule_templates=[ScheduleTemplateIn(**_template("30", "70"))], default_schedule="Thirds")
    )
    _, _, offer = await _draft(db_session)
    assert [r["name"] for r in offer.instalments] == ["Part 1", "Part 2"]
    offer = await OfferService(db_session).update(offer.id, OfferUpdate(locale="fr-CA"))
    assert [r["name"] for r in offer.instalments] == ["Partie 1", "Partie 2"]


def _quebec_pdf(locale: str, pack: dict) -> str:
    data = _data([_item("1", "Works", "1", "8425.28")], locale=locale)
    composed = pricing.compose(WORKS, currency="CAD", tax_components=GST_QST)
    data.update(totals=composed["totals"], lines=composed["lines"], currency="CAD", pack=pack)
    return " ".join("\n".join(_pages(data)).split())


def test_the_canadian_french_offer_uses_its_own_words_and_france_keeps_hers() -> None:
    quebec = _quebec_pdf("fr-CA", pack_mod.pack_for("CA", "CA-QC"))
    assert "Sous-total avant taxes" in quebec
    assert "Total taxes incluses" in quebec
    assert "9,975" in quebec
    france = _quebec_pdf("fr", pack_mod.pack_for("FR"))
    assert "Sous-total avant taxes" not in france
    assert offer_pdf._labels("fr", pack_mod.pack_for("FR")) == offer_pdf._labels("fr")
    assert pack_mod.title_for(pack_mod.pack_for("FR"), "fr") != "Soumission"


def test_the_validator_recomputes_every_tax() -> None:
    totals = pricing.compose(WORKS, currency="CAD", tax_components=GST_QST)["totals"]
    offer = {"tax_mode": "standard", "tax_components": GST_QST, "totals": totals, "currency": "CAD"}
    assert validators._tax_components_valid(offer, {}, {}) == []
    wrong = [{**totals["tax_groups"][0], "tax": "421.27"}, totals["tax_groups"][1]]
    assert validators._tax_components_valid({**offer, "totals": {**totals, "tax_groups": wrong}}, {}, {})


async def test_the_new_offer_actions_check_project_access(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.offers import router as offers_router

    async def refuse(*_args: object) -> None:
        raise HTTPException(status_code=404, detail="Offer not found")

    monkeypatch.setattr(offers_router, "_load", refuse)
    for call in (
        offers_router.refresh_offer(uuid.uuid4(), RefreshRequest(boq=True), None, "u"),
        offers_router.reload_offer_texts(uuid.uuid4(), None, "u"),
    ):
        with pytest.raises(HTTPException) as refused:
            await call
        assert refused.value.status_code == 404


def test_rates_print_without_padding() -> None:
    from app.core.tax_components import rate_text

    assert [rate_text(r) for r in ("5.0", "9.9750", Decimal("13"))] == ["5", "9.975", "13"]
