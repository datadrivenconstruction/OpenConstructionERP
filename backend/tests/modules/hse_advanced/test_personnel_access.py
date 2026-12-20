# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""PPE issues and certifications: HSE staff see the whole register, everyone else only their own records."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import select

from app.core.permissions import permission_registry
from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.hse_advanced.models import PPEIssue, SafetyCertification
from app.modules.hse_advanced.permissions import (
    PERSONNEL_READ,
    register_hse_advanced_permissions,
    sees_all_personnel_records,
)
from app.modules.hse_advanced.router import router as hse_router
from app.modules.users.models import User
from tests._pg import transactional_session
from tests.modules._site_api import http

pytestmark = pytest.mark.asyncio


def _app(session, user_id: uuid.UUID, role: str, permissions: list[str] | None = None) -> FastAPI:
    app = FastAPI()
    app.include_router(hse_router, prefix="/v1/hse")

    async def _session():
        yield session

    async def _uid() -> str:
        return str(user_id)

    async def _payload() -> dict:
        return {"sub": str(user_id), "role": role, "permissions": permissions or []}

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user_id] = _uid
    app.dependency_overrides[get_current_user_payload] = _payload
    return app


async def _user(session, role: str) -> uuid.UUID:
    user = User(email=f"hse-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", role=role)
    session.add(user)
    await session.flush()
    return user.id


@pytest_asyncio.fixture
async def world() -> AsyncIterator[tuple]:
    register_hse_advanced_permissions()
    async with transactional_session() as s:
        manager = await _user(s, "manager")
        worker = await _user(s, "viewer")
        colleague = await _user(s, "viewer")
        soon = datetime.now(UTC).date() + timedelta(days=10)
        for owner, name in ((worker, "Own"), (colleague, "Other"), (None, "Unlinked")):
            s.add(
                PPEIssue(
                    recipient_user_id=owner,
                    recipient_name=name,
                    issued_at=datetime.now(UTC),
                    issued_by=manager,
                    ppe_type="hard_hat",
                    status="issued",
                )
            )
            s.add(
                SafetyCertification(
                    owner_user_id=owner,
                    owner_name=name,
                    cert_type="First aid",
                    issue_date=datetime.now(UTC).date() - timedelta(days=300),
                    valid_until=soon,
                    status="valid",
                )
            )
        await s.commit()
        yield s, manager, worker, colleague


def _names(rows: list[dict], field: str) -> set[str]:
    return {r[field] for r in rows}


async def test_manager_sees_the_whole_register(world) -> None:
    s, manager, *_ = world
    async with http(_app(s, manager, "manager")) as c:
        assert (await c.get("/v1/hse/personnel-access")).json() == {"scope": "all"}
        ppe = (await c.get("/v1/hse/ppe-issues/")).json()
        certs = (await c.get("/v1/hse/certifications/")).json()
    assert _names(ppe, "recipient_name") == {"Own", "Other", "Unlinked"}
    assert _names(certs, "owner_name") == {"Own", "Other", "Unlinked"}


async def test_viewer_sees_only_records_about_themselves(world) -> None:
    s, _, worker, colleague = world
    async with http(_app(s, worker, "viewer")) as c:
        assert (await c.get("/v1/hse/personnel-access")).json() == {"scope": "own"}
        ppe = (await c.get("/v1/hse/ppe-issues/")).json()
        assert _names(ppe, "recipient_name") == {"Own"}
        assert (await c.get("/v1/hse/ppe-issues/", params={"recipient_user_id": str(colleague)})).json() == []
        certs = (await c.get("/v1/hse/certifications/")).json()
        assert _names(certs, "owner_name") == {"Own"}

        other_cert = next(r for r in (await _all_certs(s)) if r.owner_user_id == colleague)
        assert (await c.get(f"/v1/hse/certifications/{other_cert.id}")).status_code == 404
        own_cert = next(r for r in (await _all_certs(s)) if r.owner_user_id == worker)
        assert (await c.get(f"/v1/hse/certifications/{own_cert.id}")).status_code == 200


async def test_user_with_no_linked_record_sees_none(world) -> None:
    s, *_ = world
    outsider = await _user(s, "viewer")
    async with http(_app(s, outsider, "viewer")) as c:
        assert (await c.get("/v1/hse/ppe-issues/")).json() == []
        assert (await c.get("/v1/hse/certifications/")).json() == []
        assert (await c.get("/v1/hse/certifications/expiring", params={"days": 30})).json() == []


async def test_expiring_report_follows_the_read_rule(world) -> None:
    s, manager, worker, _ = world
    async with http(_app(s, worker, "viewer")) as c:
        rows = (await c.get("/v1/hse/certifications/expiring", params={"days": 30})).json()
    assert _names(rows, "owner_name") == {"Own"}
    async with http(_app(s, manager, "manager")) as c:
        rows = (await c.get("/v1/hse/certifications/expiring", params={"days": 30})).json()
    assert _names(rows, "owner_name") == {"Own", "Other", "Unlinked"}


async def test_writes_need_personnel_access(world) -> None:
    s, _, worker, _ = world
    own_cert = next(r for r in (await _all_certs(s)) if r.owner_user_id == worker)
    body = {"cert_type": "Rigging", "owner_name": "X", "issue_date": "2026-01-01", "valid_until": "2028-01-01"}
    # Editor-level permissions granted explicitly, personnel_read withheld.
    perms = ["hse_advanced.read", "hse_advanced.create", "hse_advanced.update"]
    async with http(_app(s, worker, "viewer", perms)) as c:
        r = await c.post("/v1/hse/certifications/", json=body)
        assert r.status_code == 403, r.text
        r = await c.patch(f"/v1/hse/certifications/{own_cert.id}", json={"cert_type": "Changed"})
        assert r.status_code == 403
    async with http(_app(s, worker, "viewer", [*perms, PERSONNEL_READ])) as c:
        r = await c.post("/v1/hse/certifications/", json=body)
        assert r.status_code == 201, r.text


async def _all_certs(s) -> list[SafetyCertification]:
    return list((await s.execute(select(SafetyCertification))).scalars().all())


async def test_default_grant_follows_the_roles_that_manage_hse() -> None:
    register_hse_advanced_permissions()
    assert permission_registry.role_has_permission("editor", PERSONNEL_READ)
    assert not permission_registry.role_has_permission("viewer", PERSONNEL_READ)
    assert sees_all_personnel_records({"role": "admin"})
    assert sees_all_personnel_records({"role": "manager"})
    assert sees_all_personnel_records({"role": "estimator"})
    assert not sees_all_personnel_records({"role": "viewer"})
    assert not sees_all_personnel_records({"role": "field_worker"})
