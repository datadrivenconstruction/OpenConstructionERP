# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Every known offer on a solicitation: ranking, lowest price and award stay separate.

Runs the same rules for a USD (2 decimals) and a KWD (3 decimals) solicitation.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.solicitations import logic
from app.modules.solicitations.schemas import (
    AwardSet,
    DocumentCreate,
    OfferCreate,
    OfferLineCreate,
    OfferUpdate,
    OurResultSet,
    SolicitationCreate,
)
from app.modules.solicitations.service import SolicitationsService
from app.modules.users.models import User
from tests._pg import isolated_engine

D = Decimal


@pytest_asyncio.fixture
async def svc():
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            session.add(User(email=f"o-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="admin"))
            await session.flush()
            yield SolicitationsService(session)


async def _sol(svc, currency="USD", country="US"):
    return await svc.create_solicitation(
        SolicitationCreate(title="Water main", currency=currency, country=country), "tester"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("currency", "country", "scale"), [("USD", "US", D("1")), ("KWD", "KW", D("0.001"))])
async def test_ranking_lowest_price_and_award_are_three_separate_facts(svc, currency, country, scale) -> None:
    sol = await _sol(svc, currency, country)

    async def offer(name, amount, rank=None, status="submitted", resp="unknown", ours=False):
        return await svc.add_offer(
            sol.id,
            OfferCreate(
                proponent_name=name,
                amount=amount,
                currency=currency,
                published_rank=rank,
                status=status,
                responsiveness=resp,
                is_ours=ours,
            ),
        )

    cheap = await offer("Cheap Co", D("1000000") * scale, rank=3, status="disqualified", resp="non_responsive")
    best = await offer("Best Co", D("1100000") * scale, rank=1, resp="responsive")
    await offer("Quit Co", D("900000") * scale, status="withdrawn")
    unknown = await offer("Silent Co", None)
    ours = await offer("Us", D("1200000") * scale, rank=2, resp="responsive", ours=True)
    assert unknown.amount is None and unknown.amount_status == "unknown"

    await svc.set_award(
        sol.id,
        AwardSet(
            lot_code="L1", offer_id=best.id, awardee_name="Best Co", amount=D("1090000") * scale, currency=currency
        ),
    )
    await svc.set_award(sol.id, AwardSet(lot_code="L2", awardee_name="Other Co", currency=currency))
    out = await svc.results(sol.id)

    assert out["offer_count"] == 5 and out["unknown_amount_count"] == 1
    assert out["lowest_submitted"][0]["offer_id"] == str(cheap.id)  # withdrawn is ignored, disqualified is not
    assert out["lowest_responsive"][0]["offer_id"] == str(best.id)
    assert [r["rank"] for r in out["published_ranking"]] == [1, 2, 3]
    assert out["published_ranking"][0]["offer_id"] == str(best.id)
    awards = {a["lot_code"]: a for a in out["awards"]}
    assert awards["L1"]["amount"] == D("1090000") * scale and awards["L2"]["amount"] is None
    assert out["our_offer_ids"] == [str(ours.id)]


@pytest.mark.asyncio
async def test_unknown_is_not_zero_and_contradictions_are_refused(svc) -> None:
    sol = await _sol(svc)
    zero = await svc.add_offer(sol.id, OfferCreate(proponent_name="Zero", amount=D("0"), currency="USD"))
    hidden = await svc.add_offer(
        sol.id, OfferCreate(proponent_name="Hidden", amount_status="not_published", currency="USD")
    )
    assert zero.amount == 0 and zero.amount_status == "published"
    assert hidden.amount is None and hidden.amount_status == "not_published"
    with pytest.raises(HTTPException) as err:
        await svc.add_offer(sol.id, OfferCreate(proponent_name="X", amount=D("5"), amount_status="not_published"))
    assert err.value.status_code == 422
    changed = await svc.update_offer(hidden.id, OfferUpdate(amount=D("7")))
    assert changed.amount_status == "published"


@pytest.mark.asyncio
async def test_lowest_price_is_never_mixed_across_currencies() -> None:
    offers = [
        {"id": "a", "amount": D("500"), "currency": "USD", "status": "submitted"},
        {"id": "b", "amount": D("400.500"), "currency": "KWD", "status": "submitted"},
    ]
    out = logic.summarize_results(offers, [])
    assert {(x["currency"], x["offer_id"]) for x in out["lowest_submitted"]} == {("USD", "a"), ("KWD", "b")}


@pytest.mark.asyncio
async def test_our_result_can_be_recorded_without_our_own_offer(svc) -> None:
    sol = await _sol(svc)
    await svc.add_offer(sol.id, OfferCreate(proponent_name="Winner", amount=D("10"), currency="USD"))
    await svc.set_our_result(sol.id, OurResultSet(our_result="not_submitted", our_result_reason="no bid, result noted"))
    out = await svc.results(sol.id)
    assert out["our_result"] == "not_submitted" and out["our_offer_ids"] == []
    assert (await svc.get_solicitation(sol.id)).our_result_reason == "no bid, result noted"


@pytest.mark.asyncio
async def test_documents_attach_to_the_solicitation_or_one_offer(svc) -> None:
    sol, other = await _sol(svc), await _sol(svc)
    offer = await svc.add_offer(sol.id, OfferCreate(proponent_name="A", amount=D("1"), currency="USD"))
    await svc.add_document(sol.id, DocumentCreate(kind="bid_tab", title="Bid tab"))
    await svc.add_document(sol.id, DocumentCreate(kind="itemized_schedule", offer_id=offer.id))
    assert len(await svc.list_documents(sol.id)) == 2
    assert [d.kind for d in await svc.list_documents(sol.id, offer.id)] == ["itemized_schedule"]
    with pytest.raises(HTTPException) as err:
        await svc.add_document(other.id, DocumentCreate(kind="offer", offer_id=offer.id))
    assert err.value.status_code == 404


@pytest.mark.asyncio
async def test_benchmarks_are_verified_comparable_and_keep_submitted_apart_from_awarded(svc) -> None:
    sol = await _sol(svc)
    offer = await svc.add_offer(sol.id, OfferCreate(proponent_name="A", amount=D("10"), currency="USD"))
    doc = await svc.add_document(sol.id, DocumentCreate(kind="itemized_schedule", offer_id=offer.id))
    await svc.add_lines(
        offer.id,
        [
            OfferLineCreate(
                description="Ductile iron pipe DN300",
                unit="m",
                unit_price=D("118.50"),
                price_kind="submitted",
                verification="verified",
                source_document_id=doc.id,
                source_page=4,
            ),
            OfferLineCreate(
                description="Ductile iron pipe DN300",
                unit="m",
                unit_price=D("112.00"),
                price_kind="awarded",
                verification="verified",
            ),
            OfferLineCreate(
                description="Ductile iron pipe DN300", unit="m", unit_price=D("99"), verification="unverified"
            ),
            OfferLineCreate(
                description="Ductile iron pipe DN300", unit="ft", unit_price=D("30"), verification="verified"
            ),
            OfferLineCreate(description="Ductile iron pipe DN300", unit="m", unit_price=None, verification="verified"),
        ],
    )
    other = await _sol(svc, "KWD", "KW")
    kwd = await svc.add_offer(other.id, OfferCreate(proponent_name="K", currency="KWD"))
    await svc.add_lines(
        kwd.id,
        [
            OfferLineCreate(
                description="Ductile iron pipe DN300", unit="m", unit_price=D("35.125"), verification="verified"
            )
        ],
    )
    usd = await svc.rate_benchmarks("ductile iron pipe dn300", "m", "usd")
    assert sorted((b["price_kind"], b["unit_price"]) for b in usd) == [
        ("awarded", D("112.00")),
        ("submitted", D("118.50")),
    ]
    assert all(b["kind"] == "benchmark" and b["substitute_for_quote"] is False for b in usd)
    sub = next(b for b in usd if b["price_kind"] == "submitted")
    assert (
        sub["source_document_id"] == str(doc.id)
        and sub["source_page"] == 4
        and sub["solicitation_title"] == "Water main"
    )
    assert [b["unit_price"] for b in await svc.rate_benchmarks("Ductile iron pipe DN300", "m", "KWD")] == [D("35.125")]
