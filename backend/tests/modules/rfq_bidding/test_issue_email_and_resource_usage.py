"""An issued RFQ is really mailed, or says that it was not; a resource knows who already asks for it."""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import AsyncIterator

import pytest
import pytest_asyncio
from fastapi import HTTPException

import app.core.email as email_package
import app.core.email.service as email_service
from app.modules.boq.models import BOQ, Position
from app.modules.contacts.models import Contact
from app.modules.costmodel.models import CostLine
from app.modules.projects.models import Project
from app.modules.rfq_bidding.issue_email import DELIVERY_KEY, send_rfq_emails
from app.modules.rfq_bidding.models import RFQ, RFQLine
from app.modules.rfq_bidding.resource_usage import load_usage
from app.modules.rfq_bidding.schemas import RFQCreate, RFQLineCreate
from app.modules.rfq_bidding.service import RFQService
from app.modules.tendering.package_contents import line_components, read_scope
from app.modules.tendering.schemas import CreatePackageFromBOQData
from app.modules.tendering.service import TenderingService
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator:
    async with transactional_session() as s:
        yield s


class _Mailer:
    """Records messages instead of sending them; ``refuse`` names a mailbox that bounces."""

    def __init__(self, refuse: str = "") -> None:
        self.refuse = refuse
        self.messages: list = []

    async def send(self, message) -> SimpleNamespace:
        self.messages.append(message)
        return SimpleNamespace(ok=message.to != self.refuse)


def _mail(monkeypatch: pytest.MonkeyPatch, *, configured: bool, refuse: str = "") -> _Mailer:
    mailer = _Mailer(refuse)
    monkeypatch.setattr(email_service, "email_delivery_enabled", lambda _settings: configured)
    monkeypatch.setattr(email_package, "get_email_service", lambda: mailer)
    return mailer


async def _project(session) -> tuple[Project, User]:
    owner = User(email=f"buyer{uuid.uuid4().hex[:8]}@firm.test", hashed_password="x", role="editor")
    session.add(owner)
    await session.flush()
    project = Project(id=uuid.uuid4(), name="North", owner_id=owner.id, currency="EUR")
    session.add(project)
    await session.flush()
    return project, owner


async def _contact(session, owner: User, email: str | None, first: str = "Ann") -> Contact:
    contact = Contact(
        contact_type="supplier", company_name="Alpha", first_name=first, primary_email=email, tenant_id=str(owner.id)
    )
    session.add(contact)
    await session.flush()
    return contact


async def _rfq(session, project: Project, contacts: list[Contact]) -> RFQ:
    rfq = RFQ(
        project_id=project.id,
        rfq_number=f"RFQ-{uuid.uuid4().hex[:6]}",
        title="Concrete",
        status="published",
        issued_to_contacts=[str(c.id) for c in contacts],
        lines=[RFQLine(line_no=1, description="Slab <b>C30</b>", unit="m3", quantity=Decimal("12.5000"))],
        bids=[],
    )
    session.add(rfq)
    await session.flush()
    return rfq


async def test_each_contact_is_mailed_once_and_a_failure_can_be_sent_again(db_session, monkeypatch) -> None:
    project, owner = await _project(db_session)
    good = await _contact(db_session, owner, "ann@alpha.test")
    bad = await _contact(db_session, owner, "bob@alpha.test", "Bob")
    silent = await _contact(db_session, owner, None)
    rfq = await _rfq(db_session, project, [good, bad, silent])

    mailer = _mail(monkeypatch, configured=True, refuse="bob@alpha.test")
    result = await send_rfq_emails(db_session, rfq, actor_id=str(owner.id))

    assert (result.sent, result.failed, result.without_email) == ([str(good.id)], [str(bad.id)], [str(silent.id)])
    first = mailer.messages[0]
    assert first.reply_to == owner.email
    assert "12.5" in first.html_body
    assert "Slab &lt;b&gt;C30&lt;/b&gt;" in first.html_body
    assert rfq.metadata_[DELIVERY_KEY][str(good.id)]["status"] == "sent"
    assert "ann@alpha.test" not in str(rfq.metadata_)

    retry = _mail(monkeypatch, configured=True)
    result = await send_rfq_emails(db_session, rfq, actor_id=str(owner.id))
    assert [m.to for m in retry.messages] == ["bob@alpha.test"]
    assert result.already_sent == [str(good.id)]


async def test_without_a_mail_server_nothing_is_sent_and_it_says_so(db_session, monkeypatch) -> None:
    project, owner = await _project(db_session)
    rfq = await _rfq(db_session, project, [await _contact(db_session, owner, "ann@alpha.test")])
    mailer = _mail(monkeypatch, configured=False)
    result = await send_rfq_emails(db_session, rfq, actor_id=str(owner.id))
    assert result.configured is False
    assert (result.sent, mailer.messages) == ([], [])
    assert DELIVERY_KEY not in (rfq.metadata_ or {})


async def test_a_cost_line_of_another_project_is_refused(db_session) -> None:
    project, _ = await _project(db_session)
    foreign, _ = await _project(db_session)
    line = CostLine(project_id=foreign.id, code="L1")
    db_session.add(line)
    await db_session.flush()
    data = RFQCreate(
        project_id=project.id, title="X", lines=[RFQLineCreate(description="Slab", unit="m3", cost_line_id=line.id)]
    )
    with pytest.raises(HTTPException) as exc:
        await RFQService(db_session).create_rfq(data)
    assert exc.value.status_code == 422


def _resource(name: str, kind: str) -> dict:
    return {"name": name, "type": kind, "unit": "h" if kind != "material" else "m3", "quantity": 1, "unit_rate": 5}


async def test_a_package_from_resources_covers_only_them_and_marks_them(db_session) -> None:
    project, _ = await _project(db_session)
    boq = BOQ(project_id=project.id, name="Bill")
    db_session.add(boq)
    await db_session.flush()
    wall = Position(
        boq_id=boq.id,
        ordinal="1",
        description="Wall",
        unit="m3",
        quantity="10",
        metadata_={"resources": [_resource("Concrete", "material"), _resource("Formwork crew", "subcontractor")]},
    )
    roof = Position(
        boq_id=boq.id,
        ordinal="2",
        description="Roof",
        unit="m3",
        quantity="4",
        metadata_={"resources": [_resource("Tiles", "material")]},
    )
    db_session.add_all([wall, roof])
    await db_session.flush()

    options = {o.name: o.key for o in await RFQService(db_session).list_boq_resources(boq.id)}
    package = await TenderingService(db_session).create_package_from_boq(
        CreatePackageFromBOQData(
            project_id=project.id, boq_id=boq.id, package_name="Crew", resource_keys=[options["Formwork crew"]]
        )
    )
    assert {str(entry["position_id"]) for entry in package.metadata_["line_item_template"]} == {str(wall.id)}
    kept = [c.name for c in line_components(wall, read_scope(package.metadata_)) if c.included]
    assert kept == ["Formwork crew"]

    rfq = await RFQService(db_session).create_rfq(
        RFQCreate(project_id=project.id, title="Tiles", boq_id=boq.id, boq_resource_keys=[options["Tiles"]])
    )
    usage = await load_usage(db_session, boq.id)
    assert {key: [(u["kind"], u["id"]) for u in uses] for key, uses in usage.items()} == {
        options["Formwork crew"]: [("tender_package", str(package.id))],
        options["Tiles"]: [("rfq", str(rfq.id))],
    }

    with pytest.raises(HTTPException) as exc:
        await TenderingService(db_session).create_package_from_boq(
            CreatePackageFromBOQData(
                project_id=project.id, boq_id=boq.id, package_name="Gone", resource_keys=["not-there"]
            )
        )
    assert exc.value.status_code == 422
