# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Every known offer on a solicitation: ranking, lowest price and award stay separate.

Runs the same rules for a USD (2 decimals) and a KWD (3 decimals) solicitation.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.solicitations import logic
from app.modules.solicitations.models import SolicitationAward
from app.modules.solicitations.schemas import (
    AwardSet,
    DocumentCreate,
    OfferCreate,
    OfferLineCreate,
    OfferUpdate,
    OurResultSet,
    SolicitationCreate,
    SolicitationUpdate,
)
from app.modules.solicitations.service import SolicitationsService
from app.modules.users.models import User
from app.modules.win_loss.models import BidOutcome
from app.modules.win_loss.schemas import BidOutcomeCreate, BidOutcomeUpdate
from app.modules.win_loss.service import WinLossService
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
                source_record_id=doc.id,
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
        sub["source_record_id"] == str(doc.id) and sub["source_page"] == 4 and sub["solicitation_title"] == "Water main"
    )
    assert [b["unit_price"] for b in await svc.rate_benchmarks("Ductile iron pipe DN300", "m", "KWD")] == [D("35.125")]


def _refused(err, code: int, reason: str) -> None:
    assert (err.value.status_code, err.value.detail["reason"]) == (code, reason)


@pytest.mark.asyncio
async def test_a_revised_price_replaces_the_original_in_the_lowest_price(svc) -> None:
    sol = await _sol(svc)
    first = await svc.add_offer(sol.id, OfferCreate(proponent_name="Acme", amount=D("900000"), currency="USD"))
    revised = await svc.add_offer(
        sol.id, OfferCreate(proponent_name="Acme", amount=D("1000000"), currency="USD", parent_offer_id=first.id)
    )
    rival = await svc.add_offer(sol.id, OfferCreate(proponent_name="Rival", amount=D("950000"), currency="USD"))
    out = await svc.results(sol.id)
    assert out["lowest_submitted"][0]["offer_id"] == out["lowest_responsive"][0]["offer_id"] == str(rival.id)
    # A withdrawn revision puts the original price back.
    await svc.update_offer(revised.id, OfferUpdate(status="withdrawn"))
    assert (await svc.results(sol.id))["lowest_submitted"][0]["offer_id"] == str(first.id)


@pytest.mark.asyncio
async def test_saving_a_lot_again_keeps_the_fields_that_were_not_sent(svc) -> None:
    sol = await _sol(svc)
    offer = await svc.add_offer(sol.id, OfferCreate(proponent_name="Best Co", amount=D("1100000"), currency="USD"))
    await svc.set_award(
        sol.id,
        AwardSet(
            lot_code="L1",
            offer_id=offer.id,
            awardee_name="Best Co",
            amount=D("1090000"),
            currency="USD",
            awarded_on=date(2026, 11, 2),
            notes="minutes p. 4",
        ),
    )
    row = await svc.set_award(sol.id, AwardSet(lot_code="L1", awardee_name="Best Co"))
    assert (row.offer_id, row.amount, row.currency) == (offer.id, D("1090000"), "USD")
    assert (row.awarded_on, row.notes) == (date(2026, 11, 2), "minutes p. 4")


@pytest.mark.asyncio
async def test_one_lot_has_one_award_however_its_code_is_typed(svc) -> None:
    sol = await _sol(svc)
    for typed in ("L1", "l1", " L1 "):
        await svc.set_award(sol.id, AwardSet(lot_code=typed, awardee_name="Best Co"))
    assert [a.lot_code for a in await svc.list_awards(sol.id)] == ["L1"]
    with pytest.raises(HTTPException) as err:
        await svc.set_award(sol.id, AwardSet(awardee_name="Other Co"))
    _refused(err, 409, "award_lot_mix")

    whole = await _sol(svc)
    await svc.set_award(whole.id, AwardSet(awardee_name="Best Co"))
    with pytest.raises(HTTPException) as err:
        await svc.set_award(whole.id, AwardSet(lot_code="L1", awardee_name="Other Co"))
    _refused(err, 409, "award_lot_mix")


@pytest.mark.asyncio
async def test_rows_written_before_lot_codes_were_normalised_still_match(svc) -> None:
    sol = await _sol(svc)
    svc.session.add_all(
        SolicitationAward(solicitation_id=sol.id, lot_code=code, awardee_name=name)
        for code, name in (("l2 ", "Old"), ("l3", "First"), ("L3 ", "Second"))
    )
    await svc.session.flush()
    await svc.set_award(sol.id, AwardSet(lot_code="L2", awardee_name="New"))
    awards = await svc.list_awards(sol.id)
    assert [(a.lot_code, a.awardee_name) for a in awards if a.awardee_name in ("Old", "New")] == [("L2", "New")]
    # Two old rows for one lot: a person has to delete one, the save does not pick a winner.
    with pytest.raises(HTTPException) as err:
        await svc.set_award(sol.id, AwardSet(lot_code="L3", awardee_name="New"))
    _refused(err, 409, "award_lot_duplicated")


@pytest.mark.asyncio
async def test_an_award_can_be_deleted_only_through_its_own_solicitation(svc) -> None:
    sol, other = await _sol(svc), await _sol(svc)
    award = await svc.set_award(sol.id, AwardSet(lot_code="LL1", awardee_name="Best Co"))
    assert (await svc.results(sol.id))["awards"][0]["id"] == str(award.id)
    with pytest.raises(HTTPException) as err:
        await svc.delete_award(other.id, award.id)
    assert err.value.status_code == 404
    await svc.delete_award(sol.id, award.id)
    assert await svc.list_awards(sol.id) == []


def test_deleting_an_award_needs_the_permission_that_sets_it() -> None:
    from app.modules.solicitations.router import router

    def gates(method: str) -> list[object]:
        (route,) = [r for r in router.routes if "/awards/" in r.path and method in r.methods]
        return [d.dependency for d in route.dependencies]

    assert gates("DELETE") == gates("PUT")


@pytest.mark.asyncio
async def test_an_award_agrees_with_its_offer(svc) -> None:
    sol = await _sol(svc)
    offer = await svc.add_offer(sol.id, OfferCreate(proponent_name="Best Co", amount=D("10"), currency="USD"))
    for data, reason in (
        (AwardSet(lot_code="L1", offer_id=offer.id, awardee_name="Other Co"), "award_name_mismatch"),
        (AwardSet(lot_code="L1", offer_id=offer.id, currency="EUR"), "award_currency_mismatch"),
        (AwardSet(lot_code="L1"), "award_needs_winner"),
    ):
        with pytest.raises(HTTPException) as err:
            await svc.set_award(sol.id, data)
        _refused(err, 422, reason)
    row = await svc.set_award(sol.id, AwardSet(lot_code="L1", offer_id=offer.id))
    assert (row.awardee_name, row.currency) == ("Best Co", "USD")
    # Another winner on a lot tied to an offer is refused instead of keeping the old price.
    with pytest.raises(HTTPException) as err:
        await svc.set_award(sol.id, AwardSet(lot_code="L1", awardee_name="Other Co"))
    _refused(err, 422, "award_name_mismatch")


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["withdrawn", "disqualified"])
async def test_an_award_to_an_offer_out_of_the_running_is_flagged(svc, status) -> None:
    sol = await _sol(svc)
    offer = await svc.add_offer(sol.id, OfferCreate(proponent_name="Best Co", amount=D("10"), currency="USD"))
    await svc.set_award(sol.id, AwardSet(lot_code="L1", offer_id=offer.id))
    assert (await svc.results(sol.id))["awards"][0]["review_flags"] == []
    await svc.update_offer(offer.id, OfferUpdate(status=status))
    assert (await svc.results(sol.id))["awards"][0]["review_flags"] == [f"offer_{status}"]


# -- our result in the bid outcome ledger -------------------------------------


async def _admin(svc) -> str:
    return str((await svc.session.execute(select(User.id))).scalars().first())


async def _bid(svc, sol, ours, *others, currency="EUR"):
    own = await svc.add_offer(
        sol.id, OfferCreate(proponent_name="We Build", is_ours=True, amount=ours, currency=currency)
    )
    rest = [
        await svc.add_offer(sol.id, OfferCreate(proponent_name=f"Bidder {i}", amount=a, currency=currency))
        for i, a in enumerate(others, start=1)
    ]
    return own, rest


async def _entries(svc) -> int:
    return (await svc.session.execute(select(func.count()).select_from(BidOutcome))).scalar_one()


@pytest.mark.asyncio
async def test_our_result_becomes_one_ledger_entry_worked_example(svc) -> None:
    user = await _admin(svc)
    sol = await _sol(svc, "EUR", "DE")
    _, (winner, _) = await _bid(svc, sol, D("1248000"), D("1215500"), D("1302400"))
    await svc.set_award(sol.id, AwardSet(offer_id=winner.id, amount=D("1215500")))
    lost = OurResultSet(our_result="lost")
    await svc.set_our_result(sol.id, lost, user)
    view = (await svc.outcome_view(sol.id, user))["entry"]
    assert (view.outcome, view.our_price, view.winning_price) == ("lost", D("1248000"), D("1215500"))
    assert (view.competitor_count, view.gap_to_winner, view.gap_to_winner_pct) == (2, D("32500"), D("2.67"))
    assert view.lost_reason is None and view.second_price is None
    assert {"our_price", "winning_price", "competitor_count", "outcome"} <= set(view.locked_fields)
    # Saving the same result again changes nothing.
    await svc.set_our_result(sol.id, lost, user)
    again = (await svc.outcome_view(sol.id, user))["entry"]
    assert again.version == view.version and await _entries(svc) == 1

    second = await _sol(svc, "EUR", "DE")
    await _bid(svc, second, D("800000"), D("850000"))
    await svc.set_our_result(second.id, OurResultSet(our_result="won"), user)
    third = await _sol(svc, "EUR", "DE")
    await _bid(svc, third, D("500000"), D("510000"))
    await svc.update_solicitation(third.id, SolicitationUpdate(status="cancelled"), user)
    assert (await svc.outcome_view(third.id, user))["entry"].outcome == "no_decision"
    summary = await WinLossService(svc.session).summary("EUR", user)
    assert (summary.won, summary.lost, summary.hit_rate_pct) == (1, 1, D("50.0"))


@pytest.mark.asyncio
async def test_unknown_stays_unknown_and_a_missing_own_price_is_explained(svc) -> None:
    user = await _admin(svc)
    sol = await _sol(svc, "KWD", "KW")
    await svc.set_our_result(sol.id, OurResultSet(our_result="lost"), user)
    assert await svc.outcome_view(sol.id, user) == {"entry": None, "reason": "own_price_missing"}
    assert "solicitations.own_offer_missing" in {f["rule_id"] for f in await svc.findings(sol.id)}
    with pytest.raises(HTTPException) as err:
        await svc.link_outcome(sol.id, None, user)
    assert err.value.detail["reason"] == "own_price_missing"
    await _bid(svc, sol, D("100.125"), currency="KWD")
    assert (await svc.outcome_view(sol.id, user))["reason"] == "not_recorded"
    entry = await svc.link_outcome(sol.id, None, user)
    assert entry.our_price == D("100.125")
    assert entry.winning_price is None and entry.competitor_count is None
    # Awards by lot do not compare with a price for everything.
    award = await svc.set_award(sol.id, AwardSet(lot_code="A", awardee_name="Other", amount=D("40")))
    assert entry.winning_price is None
    await svc.delete_award(sol.id, award.id)
    whole = await svc.set_award(sol.id, AwardSet(awardee_name="Other", amount=D("99.875")))
    assert entry.winning_price == D("99.875")
    await svc.delete_award(sol.id, whole.id)
    assert entry.winning_price is None
    # Undoing the result keeps the record.
    await svc.set_our_result(sol.id, OurResultSet(our_result="pending"), user)
    assert entry.outcome == "pending" and await _entries(svc) == 1


@pytest.mark.asyncio
async def test_a_result_without_a_bid_makes_no_entry(svc) -> None:
    user = await _admin(svc)
    sol = await _sol(svc)
    await _bid(svc, sol, D("10"), currency="USD")
    await svc.set_our_result(sol.id, OurResultSet(our_result="not_submitted"), user)
    assert await svc.outcome_view(sol.id, user) == {"entry": None, "reason": "not_submitted"}
    assert await _entries(svc) == 0


@pytest.mark.asyncio
async def test_an_entry_kept_by_hand_is_linked_and_keeps_what_only_it_knows(svc) -> None:
    user = await _admin(svc)
    ledger = WinLossService(svc.session)
    hand = await ledger.create(
        BidOutcomeCreate(
            title="Main (old name)",
            trade="civil",
            currency="EUR",
            our_price=D("1200000"),
            second_price=D("1230000"),
            lost_reason="price",
            outcome="lost",
        ),
        user,
    )
    sol = await _sol(svc, "EUR", "DE")
    await _bid(svc, sol, D("1248000"), D("1215500"))
    await svc.set_our_result(sol.id, OurResultSet(our_result="lost"), user)
    assert await _entries(svc) == 2
    # The automatic entry nobody touched gives way to the one the user names.
    await svc.link_outcome(sol.id, hand.id, user)
    assert await _entries(svc) == 1
    assert (hand.title, hand.our_price, hand.competitor_count) == ("Water main", D("1248000"), 1)
    assert (hand.trade, hand.lost_reason, hand.second_price) == ("civil", "price", D("1230000"))

    with pytest.raises(HTTPException) as err:
        await ledger.update(hand.id, BidOutcomeUpdate(our_price=D("1")), user)
    assert err.value.status_code == 409 and err.value.detail["code"] == "win_loss.from_solicitation"
    await ledger.update(hand.id, BidOutcomeUpdate(our_price=D("1248000.00"), trade="roads"), user)
    assert hand.trade == "roads"
    with pytest.raises(HTTPException) as err:
        await ledger.delete(hand.id, user)
    assert err.value.detail["code"] == "win_loss.linked_to_solicitation"

    other = await _sol(svc, "EUR", "DE")
    await _bid(svc, other, D("5"))
    with pytest.raises(HTTPException) as err:
        await svc.link_outcome(other.id, hand.id, user)
    assert err.value.detail["reason"] == "outcome_linked_elsewhere"

    await svc.unlink_outcome(sol.id, user)
    assert hand.solicitation_id is None and hand.our_price == D("1248000")
    await ledger.update(hand.id, BidOutcomeUpdate(our_price=D("1")), user)
    assert hand.our_price == D("1")


@pytest.mark.asyncio
async def test_an_edited_entry_is_not_replaced_and_currencies_are_not_mixed(svc) -> None:
    user = await _admin(svc)
    ledger = WinLossService(svc.session)
    sol = await _sol(svc, "EUR", "DE")
    await _bid(svc, sol, D("100"))
    await svc.set_our_result(sol.id, OurResultSet(our_result="lost"), user)
    auto = (await svc.outcome_view(sol.id, user))["entry"]
    await ledger.update(auto.id, BidOutcomeUpdate(notes="lost on schedule"), user)
    euro = await ledger.create(BidOutcomeCreate(title="E", currency="EUR", our_price=D("9")), user)
    dollar = await ledger.create(BidOutcomeCreate(title="D", currency="USD", our_price=D("9")), user)
    for entry, reason in ((euro, "outcome_already_linked"), (dollar, "outcome_currency_mismatch")):
        with pytest.raises(HTTPException) as err:
            await svc.link_outcome(sol.id, entry.id, user)
        assert err.value.status_code == 409 and err.value.detail["reason"] == reason
    assert await _entries(svc) == 3


@pytest.mark.asyncio
async def test_a_result_that_contradicts_the_award_is_reported(svc) -> None:
    sol = await _sol(svc, "EUR", "DE")
    own, (rival,) = await _bid(svc, sol, D("100"), D("90"))
    await svc.set_our_result(sol.id, OurResultSet(our_result="won"))

    async def reported() -> bool:
        return "solicitations.result_matches_award" in {f["rule_id"] for f in await svc.findings(sol.id)}

    assert not await reported()
    await svc.set_award(sol.id, AwardSet(offer_id=rival.id))
    assert await reported()
    await svc.set_award(sol.id, AwardSet(offer_id=own.id))
    assert not await reported()


def test_the_newest_standing_own_offer_is_our_price() -> None:
    def offer(oid, amount, parent=None, status="submitted", ours=True, name="We"):
        return {
            "id": oid,
            "parent_offer_id": parent,
            "proponent_name": name,
            "is_ours": ours,
            "status": status,
            "amount": amount,
            "currency": "EUR",
        }

    first, revised = offer(1, D("10")), offer(2, D("9"), parent=1)
    assert logic.latest_own_offer([first, revised])["id"] == 2
    assert logic.latest_own_offer([first, {**revised, "status": "withdrawn"}])["id"] == 1
    assert logic.latest_own_offer([]) is None
    # One rival with a revision and an alternative is one competitor; a zero price is no price.
    rivals = [offer(3, None, ours=False, name="Other"), offer(4, D("8"), ours=False, name=" other ")]
    assert logic.ledger_facts([offer(5, D("0")), *rivals], [], "EUR") == {"competitor_count": 1}
