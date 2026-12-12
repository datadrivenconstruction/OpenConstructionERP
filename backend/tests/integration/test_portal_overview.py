"""A client with several projects sees each one's next milestone and payment in one call.

Surface (portal-session-gated):
    GET /api/v1/portal/me/overview

* One row per project the caller holds a ``project`` rule on; a foreign project is absent.
* The next milestone is the soonest client-visible one not done; late ones count.
* The next payment is the soonest unpaid visible instalment; paid, hidden and
  non-client lines are ignored; outstanding adds up the visible unpaid lines.
* A subcontractor gets milestones but no payment fields; no rules gives an empty list.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient


@pytest.fixture(autouse=True)
def _no_detached_events(monkeypatch):
    from app.core import events

    monkeypatch.setattr(events.event_bus, "publish_detached", lambda *a, **k: None)


@pytest_asyncio.fixture(scope="module")
async def app_instance():
    from app.config import get_settings

    get_settings.cache_clear()

    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        from app.database import Base, engine
        from app.modules.contracts import models as _c  # noqa: F401
        from app.modules.portal import models as _p  # noqa: F401
        from app.modules.schedule import models as _s  # noqa: F401

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield app


@pytest_asyncio.fixture(scope="module")
async def http_client(app_instance):
    async with AsyncClient(transport=ASGITransport(app=app_instance), base_url="http://test") as ac:
        yield ac


def _iso(offset_days: int) -> str:
    return (datetime.now(UTC).date() + timedelta(days=offset_days)).isoformat()


async def _portal_user(s, now, rules, *, role="client"):
    from app.modules.portal.models import PortalAccessRule, PortalSession, PortalUser
    from app.modules.portal.service import generate_token, hash_token

    user = PortalUser(
        id=uuid.uuid4(), email=f"c-{uuid.uuid4().hex[:6]}@ov.io", portal_role=role, full_name="Owner", status="active"
    )
    s.add(user)
    await s.flush()
    for rtype, rid in rules:
        s.add(PortalAccessRule(portal_user_id=user.id, resource_type=rtype, resource_id=rid, permission="view"))
    token = generate_token()
    s.add(
        PortalSession(
            portal_user_id=user.id,
            session_token_hash=hash_token(token),
            ip_address="127.0.0.1",
            user_agent="pytest",
            started_at=now,
            last_seen_at=now,
            expires_at=now + timedelta(hours=1),
        )
    )
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture(scope="module")
async def seeded(http_client):
    from app.database import async_session_factory
    from app.modules.contracts.models import Contract, ContractMilestone
    from app.modules.projects.models import Project
    from app.modules.schedule.models import Activity, Schedule
    from app.modules.users.models import User

    now = datetime.now(UTC)
    async with async_session_factory() as s:
        owner = User(
            id=uuid.uuid4(),
            email=f"owner-{uuid.uuid4().hex[:8]}@ov.io",
            full_name="Builder",
            hashed_password="x" * 60,
            role="admin",
            is_active=True,
        )
        s.add(owner)
        await s.flush()
        tag = uuid.uuid4().hex[:6]
        a = Project(name=f"Alpha-{tag}", owner_id=owner.id, currency="USD")
        b = Project(name=f"Beta-{tag}", owner_id=owner.id, currency="EUR")
        c = Project(name=f"Gamma-{tag}", owner_id=owner.id, currency="USD")
        s.add_all([a, b, c])
        await s.flush()

        def contract(project, code, currency):
            return Contract(
                id=uuid.uuid4(),
                code=code,
                title=f"Contract {code}",
                project_id=project.id,
                contract_type="lump_sum",
                counterparty_type="client",
                currency=currency,
                total_value=Decimal("100000"),
                retention_percent=Decimal("0"),
                terms={"payment_terms": {"payment_period_days": 0}},
                status="active",
            )

        ca, cb, cc = contract(a, "A", "USD"), contract(b, "B", "EUR"), contract(c, "C", "USD")
        s.add_all([ca, cb, cc])
        await s.flush()

        def inst(ct, code, name, value, planned, *, status="pending", visible=True):
            return ContractMilestone(
                contract_id=ct.id,
                code=code,
                name=name,
                planned_date=planned,
                value=Decimal(value),
                trigger="date",
                status=status,
                client_visible=visible,
                metadata_={},
            )

        s.add_all(
            [
                inst(ca, "1", "Deposit", "10000", _iso(-30), status="paid"),
                inst(ca, "2", "Frame", "30000", _iso(9)),
                inst(ca, "3", "Handover", "40000", _iso(40)),
                inst(ca, "4", "Hidden", "5000", _iso(1), visible=False),
                inst(cb, "1", "Roof", "7000", _iso(15)),
                inst(cc, "1", "Their deposit", "1000", _iso(2)),
            ]
        )

        def sched(project):
            return Schedule(project_id=project.id, name="Main", status="draft")

        sa, sb, sc = sched(a), sched(b), sched(c)
        s.add_all([sa, sb, sc])
        await s.flush()

        def act(schedule, name, offset, *, visible=True, status="not_started"):
            return Activity(
                schedule_id=schedule.id,
                name=name,
                start_date=_iso(offset),
                end_date=_iso(offset),
                activity_type="milestone",
                status=status,
                client_visible=visible,
            )

        s.add_all(
            [
                act(sa, "Late permit", -3),
                act(sa, "Walls", 20),
                act(sa, "Secret", -10, visible=False),
                act(sa, "Done already", -20, status="completed"),
                act(sb, "Windows", 50),
                act(sc, "Their milestone", 1),
            ]
        )
        headers = {
            "both": await _portal_user(s, now, [("project", a.id), ("project", b.id)]),
            "sub": await _portal_user(s, now, [("project", a.id)], role="subcontractor"),
            "nothing": await _portal_user(s, now, []),
        }
        await s.commit()
    return {"a": str(a.id), "b": str(b.id), "c": str(c.id), "headers": headers}


URL = "/api/v1/portal/me/overview"


@pytest.mark.asyncio
async def test_one_row_per_granted_project_with_next_milestone_and_payment(http_client, seeded):
    resp = await http_client.get(URL, headers=seeded["headers"]["both"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    rows = {r["id"]: r for r in body["items"]}
    assert set(rows) == {seeded["a"], seeded["b"]}
    assert body["total"] == 2

    a = rows[seeded["a"]]
    assert a["next_milestone"]["name"] == "Late permit"
    assert a["next_milestone"]["is_late"] is True
    assert a["late_milestones"] == 1
    assert a["next_payment"]["label"] == "Frame"
    assert a["next_payment"]["currency"] == "USD"
    assert Decimal(a["next_payment"]["amount"]) == Decimal("30000")
    assert a["next_payment"]["due_date"] == _iso(9)
    # Visible unpaid lines only: the paid deposit and the hidden line are out.
    assert [(o["currency"], Decimal(o["amount"])) for o in a["outstanding"]] == [("USD", Decimal("70000"))]

    b = rows[seeded["b"]]
    assert b["next_milestone"]["name"] == "Windows"
    assert b["late_milestones"] == 0
    assert b["next_payment"]["currency"] == "EUR"
    assert [(o["currency"], Decimal(o["amount"])) for o in b["outstanding"]] == [("EUR", Decimal("7000"))]


@pytest.mark.asyncio
async def test_a_subcontractor_sees_milestones_but_no_payments(http_client, seeded):
    resp = await http_client.get(URL, headers=seeded["headers"]["sub"])
    assert resp.status_code == 200, resp.text
    (row,) = resp.json()["items"]
    assert row["id"] == seeded["a"]
    assert row["next_milestone"]["name"] == "Late permit"
    assert row["next_payment"] is None
    assert row["outstanding"] == []


@pytest.mark.asyncio
async def test_without_any_project_rule_the_list_is_empty(http_client, seeded):
    resp = await http_client.get(URL, headers=seeded["headers"]["nothing"])
    assert resp.status_code == 200
    assert resp.json() == {"items": [], "total": 0}


@pytest.mark.asyncio
async def test_no_session_is_refused(http_client, seeded):
    assert (await http_client.get(URL)).status_code in (401, 403)
