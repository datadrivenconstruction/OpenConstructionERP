"""Who may be mailed an RFQ, and that a stopped or doubled mail-out never mails anybody twice.

The mail-out commits per recipient, so these tests run on a database of their own
with real commits; the interrupted run and the second click are separate sessions.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.core.email as email_package
import app.core.email.service as email_service
from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.modules.contacts.models import Contact
from app.modules.projects.models import Project
from app.modules.rfq_bidding import router as rfq_router
from app.modules.rfq_bidding.issue_email import (
    CLAIM_TIMEOUT,
    DELIVERY_KEY,
    HISTORY_KEY,
    ROUND_KEY,
    send_rfq_emails,
)
from app.modules.rfq_bidding.models import RFQ
from app.modules.rfq_bidding.schemas import RFQCreate, RFQUpdate
from app.modules.rfq_bidding.service import RFQService
from app.modules.teams.models import RosterMember
from app.modules.users.models import User
from tests._pg import isolated_engine


class _Killed(BaseException):
    """The process went away: nothing in the mail-out may catch it."""


class _Mailer:
    """Records messages; ``on_send`` can stop, stall or refuse one."""

    def __init__(self, on_send=None) -> None:
        self.on_send = on_send
        self.messages: list = []

    @property
    def to(self) -> list[str]:
        return [m.to for m in self.messages]

    async def send(self, message) -> SimpleNamespace:
        if self.on_send is not None:
            await self.on_send(message)
        self.messages.append(message)
        return SimpleNamespace(ok=True)


@pytest.fixture
def mail(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(email_service, "email_delivery_enabled", lambda _settings: True)

    def use(on_send=None) -> _Mailer:
        mailer = _Mailer(on_send)
        monkeypatch.setattr(email_package, "get_email_service", lambda: mailer)
        return mailer

    return use


@pytest_asyncio.fixture(scope="module")
async def factory() -> AsyncIterator[async_sessionmaker]:
    async with isolated_engine() as engine:
        yield async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def _user(factory, role: str = "editor") -> str:
    async with factory() as s:
        user = User(email=f"u{uuid.uuid4().hex[:8]}@firm.test", hashed_password="x", role=role)
        s.add(user)
        await s.commit()
        return str(user.id)


async def _project(factory, owner: str) -> uuid.UUID:
    async with factory() as s:
        project = Project(name="North", owner_id=uuid.UUID(owner), currency="EUR")
        s.add(project)
        await s.commit()
        return project.id


async def _contact(factory, owner: str, email: str | None = None, *, roster_of: uuid.UUID | None = None) -> str:
    async with factory() as s:
        contact = Contact(contact_type="supplier", company_name="Alpha", primary_email=email, tenant_id=owner)
        s.add(contact)
        await s.flush()
        if roster_of is not None:
            s.add(RosterMember(project_id=roster_of, contact_id=contact.id, display_name="Tom"))
        await s.commit()
        return str(contact.id)


async def _rfq(factory, project_id: uuid.UUID, contacts: list[str], **fields) -> uuid.UUID:
    async with factory() as s:
        rfq = RFQ(
            project_id=project_id,
            rfq_number=f"RFQ-{uuid.uuid4().hex[:6]}",
            issued_to_contacts=contacts,
            **{"title": "Concrete", "status": "published", **fields},
        )
        s.add(rfq)
        await s.commit()
        return rfq.id


async def _send(factory, rfq_id: uuid.UUID, actor: str):
    async with factory() as s:
        return await send_rfq_emails(s, await RFQService(s).get_rfq(rfq_id), actor_id=actor)


async def _metadata(factory, rfq_id: uuid.UUID) -> dict:
    async with factory() as s:
        return (await s.execute(select(RFQ.metadata_).where(RFQ.id == rfq_id))).scalar_one()


async def _patch(factory, rfq_id: uuid.UUID, actor: str, **fields) -> None:
    async with factory() as s:
        await RFQService(s).update_rfq(rfq_id, RFQUpdate(**fields), actor_id=actor)
        await s.commit()


async def _firm(factory, mailboxes: int = 1) -> tuple[str, uuid.UUID, list[str]]:
    """A buyer, their project and contacts c0@alpha.test, c1@alpha.test, ..."""
    buyer = await _user(factory)
    project = await _project(factory, buyer)
    return buyer, project, [await _contact(factory, buyer, f"c{i}@alpha.test") for i in range(mailboxes)]


# ── 1. Whose contacts ───────────────────────────────────────────────────────


async def test_a_foreign_and_an_unknown_contact_get_the_same_refusal(factory) -> None:
    buyer, project, [own] = await _firm(factory)
    stranger = await _user(factory)
    foreign = await _contact(factory, stranger, "secret@other.test")
    rfq_id = await _rfq(factory, project, [own], status="draft")

    refusals = set()
    for bad in (foreign, str(uuid.uuid4()), "not-an-id"):
        async with factory() as s:
            with pytest.raises(HTTPException) as created:
                await RFQService(s).create_rfq(
                    RFQCreate(project_id=project, title="X", issued_to_contacts=[own, bad]), user_id=buyer
                )
        with pytest.raises(HTTPException) as patched:
            await _patch(factory, rfq_id, buyer, issued_to_contacts=[own, bad])
        refusals |= {(e.value.status_code, e.value.detail) for e in (created, patched)}
    assert refusals == {(422, translate("errors.rfq_contact_not_available", locale=get_locale()))}
    assert "errors." not in next(iter(refusals))[1]


async def test_own_and_roster_contacts_are_accepted_and_an_admin_may_pick_all(factory) -> None:
    buyer, project, [own] = await _firm(factory)
    stranger = await _user(factory)
    admin = await _user(factory, role="admin")
    on_team = await _contact(factory, stranger, "team@other.test", roster_of=project)
    foreign = await _contact(factory, stranger, "far@other.test")
    for actor, contacts in ((buyer, [own, on_team]), (admin, [own, foreign])):
        async with factory() as s:
            rfq = await RFQService(s).create_rfq(
                RFQCreate(project_id=project, title="X", issued_to_contacts=contacts), user_id=actor
            )
            assert rfq.issued_to_contacts == contacts


async def test_a_stored_foreign_contact_blocks_no_edit_and_gets_no_mail(factory, mail) -> None:
    buyer, project, [own] = await _firm(factory)
    foreign = await _contact(factory, await _user(factory), "secret@other.test")
    gone = str(uuid.uuid4())
    rfq_id = await _rfq(factory, project, [own, foreign, gone])

    await _patch(factory, rfq_id, buyer, title="Concrete, phase 2", issued_to_contacts=[own, foreign, gone])
    mailer = mail()
    result = await _send(factory, rfq_id, buyer)

    assert mailer.to == ["c0@alpha.test"]
    assert result.sent == [own]
    assert result.not_allowed == [foreign, gone]
    assert result.without_email == []


# ── 2. Interrupted and parallel runs ────────────────────────────────────────


async def test_a_run_killed_in_the_middle_is_continued_not_repeated(factory, mail) -> None:
    buyer, project, contacts = await _firm(factory, 4)
    rfq_id = await _rfq(factory, project, contacts)

    async def die_on_third(message) -> None:
        if message.to == "c2@alpha.test":
            raise _Killed

    first = mail(die_on_third)
    with pytest.raises(_Killed):
        await _send(factory, rfq_id, buyer)
    assert first.to == ["c0@alpha.test", "c1@alpha.test"]

    second = mail()
    result = await _send(factory, rfq_id, buyer)
    assert second.to == ["c3@alpha.test"]
    assert result.already_sent == contacts[:2]
    assert result.in_progress == [contacts[2]]

    # The claim of the dead run lapses, and only that contact is mailed again.
    async with factory() as s:
        rfq = await RFQService(s).get_rfq(rfq_id)
        log = dict(rfq.metadata_[DELIVERY_KEY])
        log[contacts[2]] = {**log[contacts[2]], "at": (datetime.now(UTC) - CLAIM_TIMEOUT * 2).isoformat()}
        rfq.metadata_ = {**rfq.metadata_, DELIVERY_KEY: log}
        await s.commit()
    third = mail()
    assert (await _send(factory, rfq_id, buyer)).sent == [contacts[2]]
    assert third.to == ["c2@alpha.test"]


async def test_one_mail_that_raises_does_not_stop_the_others(factory, mail) -> None:
    buyer, project, contacts = await _firm(factory, 3)
    rfq_id = await _rfq(factory, project, contacts)

    async def choke(message) -> None:
        if message.to == "c1@alpha.test":
            raise ValueError("unsendable")

    mail(choke)
    result = await _send(factory, rfq_id, buyer)
    assert (result.sent, result.failed) == ([contacts[0], contacts[2]], [contacts[1]])
    retry = mail()
    await _send(factory, rfq_id, buyer)
    assert retry.to == ["c1@alpha.test"]


async def test_two_clicks_in_parallel_mail_everybody_once(factory, mail) -> None:
    buyer, project, contacts = await _firm(factory, 6)
    rfq_id = await _rfq(factory, project, contacts)

    async def slow(_message) -> None:
        await asyncio.sleep(0.02)

    mailer = mail(slow)
    await asyncio.gather(_send(factory, rfq_id, buyer), _send(factory, rfq_id, buyer))
    assert sorted(mailer.to) == [f"c{i}@alpha.test" for i in range(6)]


async def test_issuing_twice_publishes_once_and_mails_once(factory, mail) -> None:
    buyer, project, contacts = await _firm(factory, 2)
    rfq_id = await _rfq(factory, project, contacts, status="draft")
    mailer = mail()

    async def issue():
        async with factory() as s:
            return await rfq_router.issue_rfq(rfq_id, buyer, {}, s, RFQService(s))

    answers = await asyncio.gather(issue(), issue())
    assert {a.status for a in answers} == {"published"}
    assert sorted(mailer.to) == ["c0@alpha.test", "c1@alpha.test"]


async def test_one_contact_written_two_ways_gets_one_mail(factory, mail) -> None:
    buyer, project, [own] = await _firm(factory)
    rfq_id = await _rfq(factory, project, [own, own.upper(), own.replace("-", "")])
    mailer = mail()
    assert (await _send(factory, rfq_id, buyer)).sent == [own]
    assert len(mailer.messages) == 1


async def test_an_edit_during_the_mail_out_keeps_the_log(factory, mail) -> None:
    buyer, project, contacts = await _firm(factory, 3)
    rfq_id = await _rfq(factory, project, contacts)

    async def edit(message) -> None:
        if message.to == "c1@alpha.test":
            await _patch(factory, rfq_id, buyer, metadata={"note": "call them"})

    mail(edit)
    await _send(factory, rfq_id, buyer)
    stored = await _metadata(factory, rfq_id)
    assert stored["note"] == "call them"
    assert {entry["status"] for entry in stored[DELIVERY_KEY].values()} == {"sent"}


# ── 3. The log belongs to the server ────────────────────────────────────────


async def test_a_client_cannot_erase_or_invent_the_delivery_log(factory, mail) -> None:
    buyer, project, [own] = await _firm(factory)
    rfq_id = await _rfq(factory, project, [own])
    mail()
    await _send(factory, rfq_id, buyer)
    before = await _metadata(factory, rfq_id)

    wipe = {DELIVERY_KEY: {}, HISTORY_KEY: [], ROUND_KEY: 9}
    await _patch(factory, rfq_id, buyer, metadata={**wipe, "note": "x"})
    await _patch(factory, rfq_id, buyer, metadata=None)
    assert await _metadata(factory, rfq_id) == {**before, "note": "x"}
    again = mail()
    await _send(factory, rfq_id, buyer)
    assert again.messages == []

    async with factory() as s:
        rfq = await RFQService(s).create_rfq(
            RFQCreate(project_id=project, title="X", metadata={**wipe, "note": "y"}), user_id=buyer
        )
        assert rfq.metadata_ == {"note": "y"}


async def test_mail_calls_are_limited_per_user_and_rfq(monkeypatch) -> None:
    monkeypatch.setattr(rfq_router, "mail_limiter", rfq_router.RateLimiter(max_requests=2, window_seconds=600))
    rfq_id = uuid.uuid4()
    for _ in range(2):
        rfq_router._limit_mail_calls("u1", rfq_id)
    with pytest.raises(HTTPException) as exc:
        rfq_router._limit_mail_calls("u1", rfq_id)
    assert exc.value.status_code == 429
    assert int(exc.value.headers["Retry-After"]) > 0
    rfq_router._limit_mail_calls("u2", rfq_id)
    rfq_router._limit_mail_calls("u1", uuid.uuid4())


# ── 4. A new version goes to everybody again ────────────────────────────────


async def test_a_reissued_version_is_mailed_again_and_the_old_log_is_kept(factory, mail) -> None:
    buyer, project, [own] = await _firm(factory)
    rfq_id = await _rfq(factory, project, [own])
    mail()
    await _send(factory, rfq_id, buyer)
    old_log = (await _metadata(factory, rfq_id))[DELIVERY_KEY]

    await _patch(factory, rfq_id, buyer, status="cancelled")
    await _patch(factory, rfq_id, buyer, status="draft", title="Concrete, revised")
    reopened = await _metadata(factory, rfq_id)
    assert DELIVERY_KEY not in reopened
    assert [past["contacts"] for past in reopened[HISTORY_KEY]] == [old_log]

    async with factory() as s:
        await RFQService(s).issue_rfq(rfq_id, actor_id=buyer)
        await s.commit()
    mailer = mail()
    result = await _send(factory, rfq_id, buyer)
    assert result.sent == [own]
    assert "Concrete, revised" in mailer.messages[0].subject


async def test_a_draft_reopened_by_the_old_release_also_starts_a_new_round(factory, mail) -> None:
    buyer, project, [own] = await _firm(factory)
    stale = {DELIVERY_KEY: {own: {"status": "sent", "at": "2026-12-01T00:00:00+00:00"}}}
    rfq_id = await _rfq(factory, project, [own], status="draft", metadata_=stale)
    async with factory() as s:
        await RFQService(s).issue_rfq(rfq_id, actor_id=buyer)
        await s.commit()
    mail()
    assert (await _send(factory, rfq_id, buyer)).sent == [own]


async def test_a_run_stops_when_the_rfq_is_reopened_under_it(factory, mail) -> None:
    buyer, project, contacts = await _firm(factory, 3)
    rfq_id = await _rfq(factory, project, contacts)

    async def reopen_and_reissue(message) -> None:
        if message.to == "c0@alpha.test":
            await _patch(factory, rfq_id, buyer, status="cancelled")
            await _patch(factory, rfq_id, buyer, status="draft")
            async with factory() as s:
                await RFQService(s).issue_rfq(rfq_id, actor_id=buyer)
                await s.commit()

    mailer = mail(reopen_and_reissue)
    result = await _send(factory, rfq_id, buyer)
    assert mailer.to == ["c0@alpha.test"]
    assert (result.sent, result.failed) == (contacts[:1], contacts[1:])
    stored = await _metadata(factory, rfq_id)
    assert stored[HISTORY_KEY][0]["contacts"][contacts[0]]["status"] == "sent"
    assert DELIVERY_KEY not in stored


# ── The subject line ────────────────────────────────────────────────────────


async def test_a_line_break_in_the_title_never_reaches_the_subject(factory, mail) -> None:
    buyer, project, [own] = await _firm(factory)
    rfq_id = await _rfq(factory, project, [own], title="Concrete\r\nBcc: all@other.test")
    mailer = mail()
    result = await _send(factory, rfq_id, buyer)
    assert result.sent == [own]
    assert "\n" not in mailer.messages[0].subject
    assert "\r" not in mailer.messages[0].subject
