"""What a bidder must upload, may replace and may remove, and who is told once it submits."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import AsyncIterator

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select

from app.modules.documents.models import Document
from app.modules.notifications._tender_subscribers import bid_recipients
from app.modules.projects.models import Project
from app.modules.subcontractors.models import Certificate, Subcontractor
from app.modules.tendering.bid_portal import BidPortalService, hash_token
from app.modules.tendering.bid_requirements import missing_files, with_defaults
from app.modules.tendering.bidder_exchange import BidderExchangeService
from app.modules.tendering.models import TenderBidFile, TenderBidInvitation, TenderPackage
from app.modules.tendering.schemas import BidPortalPricesRequest, PackageCreate, PackageUpdate
from app.modules.tendering.service import TenderingService
from app.modules.users.models import User
from tests._pg import transactional_session

PDF = b"%PDF-1.7\n%one"
PDF_TWO = b"%PDF-1.7\n%two"
LUMP = BidPortalPricesRequest(unit_prices={}, notes="", currency="EUR", pricing_mode="lump_sum", lump_sum="1000.00")


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator:
    async with transactional_session() as s:
        yield s


async def _user(session, role: str = "editor") -> User:
    user = User(email=f"u{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", role=role)
    session.add(user)
    await session.flush()
    return user


async def _seed(session, *, insurance: bool = True, directory_firm: bool = False):
    """A package with two invited firms, r1 and r2; returns (package, owner, token1, token2)."""
    owner = await _user(session)
    project = Project(id=uuid.uuid4(), name="Bid files", owner_id=owner.id, currency="EUR")
    session.add(project)
    recipient = {"id": "r1", "company_name": "First Bau", "email": "a@sub.test"}
    if directory_firm:
        sub = Subcontractor(legal_name=f"First {uuid.uuid4().hex[:6]}", trade_categories=[])
        session.add(sub)
        await session.flush()
        recipient["subcontractor_id"] = str(sub.id)
    await session.flush()
    package = TenderPackage(
        project_id=project.id,
        name="Shell",
        status="collecting",
        deadline=(datetime.now(UTC) + timedelta(days=14)).strftime("%Y-%m-%d"),
        metadata_={"insurance_required": insurance, "recipients": [recipient, {"id": "r2", "company_name": "Second"}]},
    )
    session.add(package)
    await session.flush()
    tokens = [await _invite(session, package, rid) for rid in ("r1", "r2")]
    await session.commit()
    return package, owner, *tokens


async def _invite(session, package, recipient_id: str) -> str:
    token = uuid.uuid4().hex
    session.add(
        TenderBidInvitation(
            package_id=package.id,
            recipient_id=recipient_id,
            company_name=recipient_id,
            email=f"{recipient_id}@sub.test",
            token_hash=hash_token(token),
            expires_at=datetime.now(UTC) + timedelta(days=10),
        )
    )
    await session.flush()
    return token


async def _kinds(session, package) -> list[str]:
    rows = await session.execute(select(TenderBidFile.kind).where(TenderBidFile.package_id == package.id))
    return sorted(rows.scalars().all())


def test_what_is_missing_depends_on_the_price_form_and_the_package() -> None:
    assert missing_files(pricing_mode="lump_sum", needs_insurance=True, kinds=set()) == ["offer_pdf", "insurance"]
    assert missing_files(pricing_mode="unit_price", needs_insurance=False, kinds=set()) == []
    assert missing_files(pricing_mode="lump_sum", needs_insurance=True, kinds={"offer_pdf", "insurance"}) == []


def test_a_new_package_asks_for_insurance_unless_told_otherwise() -> None:
    assert with_defaults({})["insurance_required"] is True
    assert with_defaults({"insurance_required": False})["insurance_required"] is False


@pytest.mark.asyncio
async def test_a_lump_sum_needs_the_offer_pdf_and_the_certificate(db_session) -> None:
    package, _owner, token, _other = await _seed(db_session)
    portal, exchange = BidPortalService(db_session), BidderExchangeService(db_session)
    with pytest.raises(HTTPException) as err:
        await portal.submit(token, LUMP)
    assert err.value.status_code == 422
    assert err.value.detail == {"code": "bid_files_missing", "missing": ["offer_pdf", "insurance"]}

    await exchange.upload(token, "offer_pdf", "offer.pdf", PDF)
    view = await exchange.upload(token, "insurance", "coi.pdf", PDF)
    assert view.insurance_required is True
    done = await portal.submit(token, LUMP)
    assert (done.state, done.bid_amount) == ("submitted", "1000.00")
    # The other firm's uploads never count for this one, and the reverse.
    with pytest.raises(HTTPException):
        await portal.submit(_other, LUMP)
    assert await _kinds(db_session, package) == ["insurance", "offer_pdf"]


@pytest.mark.asyncio
async def test_the_buyer_switches_the_certificate_off_per_package(db_session) -> None:
    package, owner, token, _ = await _seed(db_session)
    service = TenderingService(db_session)
    await service.update_package(package.id, PackageUpdate(insurance_required=False))
    await BidderExchangeService(db_session).upload(token, "offer_pdf", "offer.pdf", PDF)
    assert (await BidPortalService(db_session).submit(token, LUMP)).state == "submitted"
    fresh = await service.create_package(PackageCreate(project_id=package.project_id, name="New"))
    assert fresh.metadata_["insurance_required"] is True


@pytest.mark.asyncio
async def test_a_second_offer_replaces_the_first_and_attachments_add_up(db_session) -> None:
    package, _owner, token, _ = await _seed(db_session)
    exchange = BidderExchangeService(db_session)
    await exchange.upload(token, "offer_pdf", "one.pdf", PDF)
    await exchange.upload(token, "attachment", "a.pdf", PDF)
    await exchange.upload(token, "attachment", "b.pdf", PDF)
    view = await exchange.upload(token, "offer_pdf", "two.pdf", PDF_TWO)
    assert sorted((f.kind, f.file_name) for f in view.files) == [
        ("attachment", "a.pdf"),
        ("attachment", "b.pdf"),
        ("offer_pdf", "two.pdf"),
    ]
    docs = await db_session.execute(select(Document.name).where(Document.project_id == package.project_id))
    assert "one.pdf" not in docs.scalars().all()


@pytest.mark.asyncio
async def test_a_full_list_still_lets_the_offer_be_replaced(db_session, monkeypatch) -> None:
    monkeypatch.setattr("app.modules.tendering.bidder_exchange.MAX_FILES_PER_BIDDER", 2)
    _package, _owner, token, _ = await _seed(db_session)
    exchange = BidderExchangeService(db_session)
    await exchange.upload(token, "offer_pdf", "one.pdf", PDF)
    await exchange.upload(token, "attachment", "a.pdf", PDF)
    view = await exchange.upload(token, "offer_pdf", "two.pdf", PDF_TWO)
    assert sorted(f.file_name for f in view.files) == ["a.pdf", "two.pdf"]
    with pytest.raises(HTTPException) as refused:
        await exchange.upload(token, "attachment", "b.pdf", PDF)
    assert refused.value.detail == "too_many_files"


@pytest.mark.asyncio
async def test_a_firm_never_sees_or_removes_the_file_of_another(db_session) -> None:
    package, _owner, token, other = await _seed(db_session)
    foreign_package, _o, foreign_token, _t = await _seed(db_session)
    exchange = BidderExchangeService(db_session)
    view = await exchange.upload(token, "offer_pdf", "offer.pdf", PDF)
    file_id = view.files[0].id
    assert (await exchange.view(other)).files == []
    # The same firm id on another package is still a different link.
    for stranger in (other, foreign_token):
        with pytest.raises(HTTPException) as err:
            await exchange.remove_file(stranger, file_id)
        assert (err.value.status_code, err.value.detail) == (404, "file_not_found")
    assert await _kinds(db_session, package) == ["offer_pdf"]
    assert (await exchange.remove_file(token, file_id)).files == []
    assert await _kinds(db_session, package) == []


@pytest.mark.asyncio
async def test_removing_a_certificate_takes_it_out_of_the_register_until_it_is_reviewed(db_session) -> None:
    package, _owner, token, _ = await _seed(db_session, directory_firm=True)
    exchange = BidderExchangeService(db_session)
    first = await exchange.upload(token, "insurance", "coi.pdf", PDF)
    await exchange.remove_file(token, first.files[0].id)
    assert (await db_session.execute(select(Certificate))).scalars().all() == []

    second = await exchange.upload(token, "insurance", "coi.pdf", PDF)
    cert = (await db_session.execute(select(Certificate))).scalars().one()
    cert.metadata_ = {**cert.metadata_, "review": {"verified_at": "2026-01-01"}}
    await db_session.flush()
    assert (await exchange.remove_file(token, second.files[0].id)).files == []
    # The buyer already relied on it, so the register and the file stay.
    assert len((await db_session.execute(select(Certificate))).scalars().all()) == 1
    assert await _kinds(db_session, package) == ["superseded"]


@pytest.mark.asyncio
async def test_a_submitted_bid_keeps_its_files_even_after_a_reopen(db_session) -> None:
    package, _owner, token, _ = await _seed(db_session, insurance=False)
    exchange, portal = BidderExchangeService(db_session), BidPortalService(db_session)
    view = await exchange.upload(token, "offer_pdf", "offer.pdf", PDF)
    await portal.submit(token, LUMP)
    for attempt in (
        exchange.remove_file(token, view.files[0].id),
        exchange.upload(token, "offer_pdf", "two.pdf", PDF_TWO),
    ):
        with pytest.raises(HTTPException) as err:
            await attempt
        assert (err.value.status_code, err.value.detail) == (409, "bid_already_submitted")

    reopened = await _invite(db_session, package, "r1")
    after = await exchange.upload(reopened, "offer_pdf", "two.pdf", PDF_TWO)
    assert [f.file_name for f in after.files] == ["two.pdf"]
    assert await _kinds(db_session, package) == ["offer_pdf", "superseded"]


@pytest.mark.asyncio
async def test_submitting_announces_the_bid_after_the_commit(db_session, monkeypatch) -> None:
    from app.modules.tendering import bid_portal

    sent: list[tuple[str, dict]] = []
    monkeypatch.setattr(bid_portal, "publish_after_commit", lambda _s, name, data, **_k: sent.append((name, data)))
    package, _owner, token, _ = await _seed(db_session, insurance=False)
    await BidderExchangeService(db_session).upload(token, "offer_pdf", "offer.pdf", PDF)
    await BidPortalService(db_session).submit(token, LUMP)
    assert [name for name, _ in sent] == ["tendering.bid.received"]
    assert sent[0][1]["package_id"] == str(package.id)


@pytest.mark.asyncio
async def test_the_package_people_with_access_are_told_else_the_managers(db_session) -> None:
    package, owner, _t, _o = await _seed(db_session)
    outsider, admin = await _user(db_session), await _user(db_session, "admin")
    package.buyer_id = str(outsider.id)
    # The buyer lost access to the project: the owner is told instead.
    assert await bid_recipients(db_session, package, None) == [owner.id]
    package.estimator_id = str(admin.id)
    assert await bid_recipients(db_session, package, str(admin.id)) == [admin.id]
    package.buyer_id = str(owner.id)
    assert await bid_recipients(db_session, package, None) == [owner.id, admin.id]


@pytest.mark.asyncio
@pytest.mark.parametrize("sealed", [False, True])
async def test_the_notification_reaches_inbox_and_mail_without_an_amount(db_session, monkeypatch, sealed) -> None:
    from contextlib import asynccontextmanager

    from app.core.events import Event
    from app.modules.notifications import _tender_subscribers as subs
    from app.modules.notifications.models import Notification
    from app.modules.tendering.models import TenderBid
    from app.modules.tendering.sealed import SealedTenderService

    package, owner, _t, _o = await _seed(db_session)
    bid = TenderBid(package_id=package.id, company_name="First Bau", total_amount="98765.00", currency="EUR")
    db_session.add(bid)
    await db_session.flush()

    @asynccontextmanager
    async def same_session():
        yield db_session

    async def sealing(_self, _package_id):
        return object() if sealed else None

    mails: list[tuple[str, dict]] = []
    monkeypatch.setattr(subs, "async_session_factory", same_session)
    monkeypatch.setattr(SealedTenderService, "get", sealing)
    monkeypatch.setattr(subs, "_flush_outbox", mails.extend)
    await subs._on_bid_received(Event(name="tendering.bid.received", data={"bid_id": str(bid.id)}))

    row = (await db_session.execute(select(Notification).where(Notification.user_id == owner.id))).scalars().one()
    assert row.action_url == f"/tendering?package={package.id}"
    assert ("company" in row.body_context) is not sealed
    assert "98765" not in str(row.body_context)
    assert [name for name, _ in mails] == ["notifications.dispatch.email"]


@pytest.mark.asyncio
async def test_declining_announces_it_once_after_the_commit(db_session, monkeypatch) -> None:
    from app.modules.tendering import bidder_exchange

    sent: list[tuple[str, dict]] = []
    monkeypatch.setattr(bidder_exchange, "publish_after_commit", lambda _s, name, data, **_k: sent.append((name, data)))
    package, _owner, token, _ = await _seed(db_session)
    exchange = BidderExchangeService(db_session)
    await exchange.decline(token, "No capacity")
    await exchange.decline(token, "No capacity")
    assert [(name, data["package_id"]) for name, data in sent] == [("tendering.bid.declined", str(package.id))]


@pytest.mark.asyncio
@pytest.mark.parametrize("sealed", [False, True])
@pytest.mark.parametrize("muted", [False, True])
async def test_a_decline_reaches_the_buyer_as_the_preferences_say(db_session, monkeypatch, sealed, muted) -> None:
    from contextlib import asynccontextmanager

    from app.core.events import Event
    from app.modules.notifications import _tender_subscribers as subs
    from app.modules.notifications.models import Notification, NotificationPreference
    from app.modules.tendering.sealed import SealedTenderService

    package, owner, token, _ = await _seed(db_session)
    invitation = (
        await db_session.execute(select(TenderBidInvitation).where(TenderBidInvitation.token_hash == hash_token(token)))
    ).scalar_one()
    await BidderExchangeService(db_session).decline(token, "No capacity")
    if muted:
        for channel in ("inapp", "email"):
            db_session.add(
                NotificationPreference(
                    user_id=owner.id, event_type="tendering.bid.declined", channel=channel, enabled=False
                )
            )
        await db_session.flush()

    @asynccontextmanager
    async def same_session():
        yield db_session

    async def sealing(_self, _package_id):
        return object() if sealed else None

    mails: list[tuple[str, dict]] = []
    monkeypatch.setattr(subs, "async_session_factory", same_session)
    monkeypatch.setattr(SealedTenderService, "get", sealing)
    monkeypatch.setattr(subs, "_flush_outbox", mails.extend)
    await subs._on_bid_declined(Event(name="tendering.bid.declined", data={"invitation_id": str(invitation.id)}))

    rows = (await db_session.execute(select(Notification).where(Notification.user_id == owner.id))).scalars().all()
    assert (len(rows), len(mails)) == ((0, 0) if muted else (1, 1))
    if rows:
        assert rows[0].action_url == f"/tendering?package={package.id}"
        assert ("company" in rows[0].body_context) is not sealed
