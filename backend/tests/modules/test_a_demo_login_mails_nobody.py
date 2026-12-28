"""A demo login is open to anybody, so no route may mail other people on its behalf."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import update

from app.core.demo_mail import demo_mail_message
from app.core.email.base import DeliveryResult
from app.core.email.service import EmailService
from app.core.events import event_bus
from app.modules.portal.models import PortalMagicLink
from app.modules.portal.router import router as portal_router
from app.modules.property_dev.router import router as property_dev_router
from app.modules.reporting.router import router as reporting_router
from app.modules.rfq_bidding.router import router as rfq_router
from app.modules.tendering.router import router as tendering_router
from tests._pg import transactional_session
from tests.modules._lane_http import PACKS, http, make_app, make_project, make_user

VENDOR = "bids@alpha-build.com"


def _no_subscribers(*_args, **_kwargs) -> None:
    """Subscribers open a session of their own; here they would run on the one the test is using."""


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        yield s


@pytest.fixture
def outbox(monkeypatch) -> list[str]:
    """Mail works, and every address that would have been mailed lands here."""
    sent: list[str] = []

    async def _send(_self, message) -> DeliveryResult:
        sent.append(message.to)
        return DeliveryResult.success("memory")

    monkeypatch.setattr(EmailService, "send", _send)
    monkeypatch.setattr("app.core.email.email_delivery_enabled", lambda _settings: True)
    monkeypatch.setattr("app.core.email.service.email_delivery_enabled", lambda _settings: True)
    return sent


@pytest_asyncio.fixture(params=["demo", "person"])
async def caller(request, session, monkeypatch):
    """The same request once from a demo login and once from an ordinary user."""
    user = await make_user(session, role="admin")
    if request.param == "demo":
        monkeypatch.setattr("app.core.demo_accounts.DEMO_ACCOUNT_EMAILS", frozenset({user.email}))
    user_id = user.id
    project = await make_project(session, user, PACKS[1])
    return request.param == "demo", user_id, project.id


async def _post(router, session, user_id, path: str, body: dict | None = None):
    async with http(make_app(router, "/x", session, user_id)) as client:
        return await client.post(f"/x{path}", json=body or {})


@pytest.mark.parametrize(
    ("router", "path"),
    [
        (tendering_router, "/packages/{id}/distribute/"),
        (tendering_router, "/packages/{id}/reminders/send/"),
        (tendering_router, "/packages/{id}/rejections/send/"),
        (property_dev_router, "/documents/email"),
    ],
    ids=["tender_invitations", "tender_reminders", "tender_rejections", "property_documents"],
)
async def test_a_route_that_only_mails_refuses_a_demo_login(session, outbox, caller, router, path) -> None:
    demo, user_id, _ = caller
    response = await _post(router, session, user_id, path.format(id=uuid.uuid4()))
    refused = response.status_code == 403 and response.json()["detail"] == demo_mail_message()
    assert refused is demo, response.text
    assert outbox == []


@pytest.mark.parametrize(("status", "action"), [("draft", "issue"), ("published", "send-email")])
async def test_an_rfq_is_issued_but_not_mailed(session, outbox, caller, status, action) -> None:
    from app.modules.contacts.models import Contact
    from app.modules.rfq_bidding.models import RFQ, RFQLine

    demo, user_id, project_id = caller
    contact = Contact(contact_type="supplier", company_name="Alpha", primary_email=VENDOR)
    session.add(contact)
    await session.flush()
    contact_id = str(contact.id)
    rfq = RFQ(
        project_id=project_id,
        rfq_number=f"RFQ-{uuid.uuid4().hex[:6]}",
        title="Concrete",
        status=status,
        issued_to_contacts=[contact_id],
        lines=[RFQLine(line_no=1, description="Slab", unit="m3", quantity=Decimal(12))],
        bids=[],
    )
    session.add(rfq)
    await session.flush()

    response = await _post(rfq_router, session, user_id, f"/{rfq.id}/{action}/")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "published"
    assert outbox == ([] if demo else [VENDOR])
    assert body["email_result"]["failed"] == ([contact_id] if demo else [])
    assert body["email_result"]["refusal"] == (demo_mail_message() if demo else "")


async def _package(session, project_id, **metadata):
    from app.modules.tendering.models import TenderPackage

    recipient = {"id": "r1", "company_name": "Alpha", "email": VENDOR, "status": "sent"}
    package = TenderPackage(
        project_id=project_id, name="Drywall", status="issued", metadata_={"recipients": [recipient], **metadata}
    )
    session.add(package)
    await session.flush()
    return package


async def test_an_addendum_is_published_but_not_mailed(session, outbox, caller) -> None:
    demo, user_id, project_id = caller
    addendum = {"id": str(uuid.uuid4()), "revision_no": 1, "title": "New slab", "published_at": None}
    await _package(session, project_id, addenda=[addendum])

    response = await _post(tendering_router, session, user_id, f"/addenda/{addendum['id']}/publish/")

    assert response.status_code == 200, response.text
    assert response.json()["published_at"]
    assert outbox == ([] if demo else [VENDOR])


async def test_an_answer_is_published_but_not_mailed(session, outbox, caller) -> None:
    from app.modules.tendering.models import TenderClarification

    demo, user_id, project_id = caller
    package = await _package(session, project_id)
    row = TenderClarification(
        package_id=package.id, question="Which board?", answer="Type A", asked_at=datetime.now(UTC), status="answered"
    )
    session.add(row)
    await session.flush()

    response = await _post(
        tendering_router, session, user_id, f"/packages/{package.id}/clarifications/{row.id}/publish/"
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "published"
    assert outbox == ([] if demo else [VENDOR])


async def _template(session, project_id, user_id, **schedule):
    from app.modules.reporting.models import ReportTemplate

    template = ReportTemplate(
        name="Weekly",
        report_type="project_status",
        project_id_scope=project_id,
        created_by=user_id,
        recipients=[VENDOR],
        **schedule,
    )
    session.add(template)
    await session.flush()
    return template


async def test_a_report_runs_now_but_is_not_mailed(session, outbox, caller) -> None:
    demo, user_id, project_id = caller
    template = await _template(session, project_id, user_id)

    response = await _post(reporting_router, session, user_id, f"/templates/{template.id}/run-now/")

    assert response.status_code == 201, response.text
    assert outbox == ([] if demo else [VENDOR])


async def test_a_scheduled_report_of_a_demo_login_is_not_mailed(session, outbox, caller, monkeypatch) -> None:
    from contextlib import asynccontextmanager

    from app.core.processes.builtin import reports_tick
    from app.modules.reporting.service import ReportingService

    demo, user_id, project_id = caller
    template = await _template(session, project_id, user_id, is_scheduled=True, schedule_cron="0 9 * * 1")

    @asynccontextmanager
    async def _factory():
        yield session

    async def _due(_self, _now):
        return [template]

    monkeypatch.setattr("app.database.async_session_factory", _factory)
    monkeypatch.setattr(event_bus, "publish_detached", _no_subscribers)
    monkeypatch.setattr(ReportingService, "list_due_templates", _due)
    await reports_tick()

    assert template.last_run_at is not None
    assert outbox == ([] if demo else [VENDOR])


async def test_a_dossier_is_not_mailed_by_a_demo_login(session, outbox, caller, monkeypatch) -> None:
    from app.modules.closeout.dossier_service import DossierService
    from app.modules.closeout.models import CloseoutDelivery, CloseoutDossier, CloseoutPackage

    demo, user_id, project_id = caller
    package = CloseoutPackage(project_id=project_id, title="Handover")
    session.add(package)
    await session.flush()
    dossier = CloseoutDossier(package_id=package.id, project_id=project_id, status="built", file_path="a.zip")
    delivery = CloseoutDelivery(channel="email", recipient=VENDOR, delivered_by=str(user_id))

    ok, _code, _label, detail = await DossierService(session)._send(dossier, delivery, {}, "https://x.example/s", None)

    assert ok is not demo
    assert detail == (demo_mail_message() if demo else None)
    assert outbox == ([] if demo else [VENDOR])


async def test_a_portal_invitation_gives_the_link_but_is_not_mailed(session, outbox, caller) -> None:
    demo, user_id, _ = caller
    body = {"email": VENDOR, "portal_role": "client"}

    invited = await _post(portal_router, session, user_id, "/admin/users/invite", body)
    assert invited.status_code == 201, invited.text
    portal_user = invited.json()["user"]["id"]
    again = await _post(portal_router, session, user_id, f"/admin/users/{portal_user}/resend-invite")
    assert again.status_code in (200, 201), again.text

    for answer in (invited.json(), again.json()):
        assert answer["magic_link_token"]
        assert answer["email_status"] == ("failed" if demo else "sent")
    assert outbox == ([] if demo else [VENDOR, VENDOR])


async def test_a_guest_of_a_demo_login_gets_no_sign_in_link_by_mail(session, outbox, caller, monkeypatch) -> None:
    from contextlib import asynccontextmanager

    demo, user_id, _ = caller

    @asynccontextmanager
    async def _factory():
        yield session

    async def _expire_interval():
        await session.execute(update(PortalMagicLink).values(created_at=datetime.now(UTC) - timedelta(hours=1)))
        await session.flush()

    monkeypatch.setattr("app.database.async_session_factory", _factory)
    monkeypatch.setattr(event_bus, "publish_detached", _no_subscribers)
    invite = {"email": VENDOR, "portal_role": "client", "send_email": False}
    assert (await _post(portal_router, session, user_id, "/admin/users/invite", invite)).status_code == 201
    await _expire_interval()

    unknown = await _post(portal_router, session, user_id, "/auth/magic-link", {"email": "ghost@alpha-build.com"})
    known = await _post(portal_router, session, user_id, "/auth/magic-link", {"email": VENDOR})
    assert unknown.status_code == known.status_code == 202
    assert unknown.json() == known.json()
    assert outbox == ([] if demo else [VENDOR])

    # Once a real person has invited the same guest, links go out, and a demo login cannot undo that.
    person = (await make_user(session, role="admin")).id
    for inviter in (person, user_id):
        await _post(portal_router, session, inviter, "/admin/users/invite", invite)
    await _expire_interval()
    outbox.clear()
    await _post(portal_router, session, user_id, "/auth/magic-link", {"email": VENDOR})
    assert outbox == [VENDOR]
