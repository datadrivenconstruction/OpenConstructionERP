"""Digest: stale queued approvals are dropped; the send slot is claimed once."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio

from app.modules.approval_routes.models import Instance, Route
from app.modules.notifications.digest_content import DigestItem
from app.modules.notifications.digest_service import DigestService
from app.modules.notifications.models import NotificationDigestSetting
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


@pytest_asyncio.fixture
async def ctx():
    async with transactional_session() as s:
        user = User(id=uuid.uuid4(), email=f"u-{uuid.uuid4().hex[:6]}@test.io", hashed_password="x", full_name="U")
        s.add(user)
        await s.flush()
        project = Project(
            id=uuid.uuid4(), name="Tower", currency="EUR", status="active", owner_id=user.id, metadata_={}
        )
        s.add(project)
        await s.flush()
        route = Route(id=uuid.uuid4(), project_id=project.id, name="r", target_kind="rfi", is_active=True)
        s.add(route)
        await s.commit()
        yield {"s": s, "user": user, "route": route}


async def _instance(ctx, status):
    inst = Instance(
        id=uuid.uuid4(),
        route_id=ctx["route"].id,
        target_kind="rfi",
        target_id=uuid.uuid4(),
        status=status,
        started_at=NOW,
    )
    ctx["s"].add(inst)
    await ctx["s"].flush()
    return inst


def _item(entity_id, category="approval_waiting"):
    return DigestItem(
        category=category, title="t", project_id=None, entity_type="approval", entity_id=entity_id, since=NOW
    )


@pytest.mark.asyncio
async def test_decided_approvals_are_dropped_pending_and_others_kept(ctx):
    svc = DigestService(ctx["s"])
    pending = await _instance(ctx, "pending")
    approved = await _instance(ctx, "approved")
    rejected = await _instance(ctx, "rejected")
    items = [
        _item(str(pending.id)),
        _item(str(approved.id)),
        _item(str(rejected.id)),
        _item(str(approved.id), category="issue_overdue"),  # other category untouched
        _item("not-a-uuid"),  # unparseable id kept, no crash
        _item(str(uuid.uuid4())),  # unknown instance kept
        _item(""),  # no entity id kept
    ]
    kept = await svc._drop_decided_approvals(items)
    assert [i.entity_id for i in kept] == [str(pending.id), str(approved.id), "not-a-uuid", items[5].entity_id, ""]
    assert kept[1].category == "issue_overdue"


@pytest.mark.asyncio
async def test_drop_decided_approvals_empty_and_no_approvals(ctx):
    svc = DigestService(ctx["s"])
    assert await svc._drop_decided_approvals([]) == []
    only = [_item("x", category="ncr_due")]
    assert await svc._drop_decided_approvals(only) == only


@pytest.mark.asyncio
async def test_slot_claim_is_taken_once(ctx):
    s, user = ctx["s"], ctx["user"]
    svc = DigestService(s)
    setting = await svc.upsert_setting(user.id, enabled=True, channels=["email"], timezone="UTC", send_hour=6)
    assert setting.last_sent_at is None
    assert await svc._claim_slot(NotificationDigestSetting, setting, NOW) is True
    # A second worker holding the stale snapshot (last_sent_at None) loses.
    assert await svc._claim_slot(NotificationDigestSetting, setting, NOW + timedelta(minutes=1)) is False
    await s.refresh(setting)
    assert setting.last_sent_at == NOW
    # A fresh snapshot can claim the next slot.
    assert await svc._claim_slot(NotificationDigestSetting, setting, NOW + timedelta(days=1)) is True
