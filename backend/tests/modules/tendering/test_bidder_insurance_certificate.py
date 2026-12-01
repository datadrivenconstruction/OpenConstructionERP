"""An insurance certificate sent through a bidder link lands in the subcontractor's certificate register."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException

from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.projects.models import Project
from app.modules.subcontractors.models import Subcontractor
from app.modules.subcontractors.permissions import register_subcontractors_permissions
from app.modules.subcontractors.router import router as subs_router
from app.modules.tendering.bid_portal import hash_token
from app.modules.tendering.bidder_exchange import BidderExchangeService
from app.modules.tendering.models import TenderBidInvitation, TenderPackage
from app.modules.users.models import User
from tests._pg import transactional_session

PDF = b"%PDF-1.7\n%coi"


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator:
    async with transactional_session() as s:
        yield s


async def _seed(session, *, directory_firm: bool):
    user = User(email=f"u{uuid.uuid4().hex[:8]}@example.com", hashed_password="x")
    session.add(user)
    await session.flush()
    project = Project(id=uuid.uuid4(), name="Coi link", owner_id=user.id, currency="EUR")
    session.add(project)
    sub = Subcontractor(legal_name=f"Cover {uuid.uuid4().hex[:6]}", trade_categories=[])
    session.add(sub)
    await session.flush()
    recipient = {"id": "r1", "company_name": "Cover Bau", "email": "a@sub.test"}
    if directory_firm:
        recipient["subcontractor_id"] = str(sub.id)
    package = TenderPackage(
        project_id=project.id,
        name="Coi package",
        status="draft",
        deadline=(datetime.now(UTC) + timedelta(days=14)).strftime("%Y-%m-%d"),
        metadata_={"recipients": [recipient]},
    )
    session.add(package)
    await session.flush()
    token = uuid.uuid4().hex
    session.add(
        TenderBidInvitation(
            package_id=package.id,
            recipient_id="r1",
            company_name="Cover Bau",
            email="a@sub.test",
            token_hash=hash_token(token),
            expires_at=datetime.now(UTC) + timedelta(days=10),
        )
    )
    await session.commit()
    return str(user.id), sub.id, token


def _client(session, caller: str):
    register_subcontractors_permissions()
    app = FastAPI()
    app.include_router(subs_router, prefix="/v1/subcontractors")

    async def _session():
        yield session

    async def _user() -> str:
        return caller

    async def _payload() -> dict:
        return {"sub": caller, "role": "admin", "permissions": []}

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user_id] = _user
    app.dependency_overrides[get_current_user_payload] = _payload
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_insurance_from_a_bidder_link_waits_for_review(db_session) -> None:
    caller, sub_id, token = await _seed(db_session, directory_firm=True)
    until = date.today() + timedelta(days=300)
    await BidderExchangeService(db_session).upload(token, "insurance", "coi.pdf", PDF, until)
    await db_session.commit()
    async with _client(db_session, caller) as c:
        rows = (await c.get(f"/v1/subcontractors/certificates/?subcontractor_id={sub_id}")).json()
        assert len(rows) == 1
        assert rows[0]["cert_type"] == "insurance"
        assert rows[0]["valid_until"] == until.isoformat()
        assert rows[0]["review_status"] == "awaiting_review"
        dl = await c.get(f"/v1/subcontractors/certificates/{rows[0]['id']}/download")
        assert dl.status_code == 200 and dl.content == PDF
        ok = await c.post(f"/v1/subcontractors/certificates/{rows[0]['id']}/verify")
        assert ok.json()["review_status"] == "verified"


@pytest.mark.asyncio
async def test_insurance_from_a_firm_outside_the_directory_is_only_filed(db_session) -> None:
    caller, sub_id, token = await _seed(db_session, directory_firm=False)
    view = await BidderExchangeService(db_session).upload(token, "insurance", "coi.pdf", PDF, None)
    await db_session.commit()
    assert [f.kind for f in view.files] == ["insurance"]
    async with _client(db_session, caller) as c:
        assert (await c.get(f"/v1/subcontractors/certificates/?subcontractor_id={sub_id}")).json() == []


@pytest.mark.asyncio
async def test_insurance_must_be_a_pdf_or_image(db_session) -> None:
    _caller, _sub, token = await _seed(db_session, directory_firm=True)
    with pytest.raises(HTTPException) as err:
        await BidderExchangeService(db_session).upload(token, "insurance", "coi.docx", b"PK\x03\x04" + b"\x00" * 40)
    assert err.value.status_code == 422
