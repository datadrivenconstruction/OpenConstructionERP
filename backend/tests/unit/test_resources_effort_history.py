"""Effort suggestions from history and the incremental assignment feed."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal as D

import pytest
from fastapi import HTTPException

from app.modules.resources import effort_history as eh
from app.modules.resources.models import Assignment, Resource
from tests._pg import transactional_session

P = uuid.uuid4()


def test_too_little_history_gives_no_suggestion():
    out = eh.suggest([(D("40"), 5, D("40")), (D("20"), 5, None)], 10)
    assert out["confidence"] == "none" and out["suggested_effort_h"] is None


def test_median_rate_scales_to_the_requested_window_and_overrun_is_reported():
    samples = [(D("40"), 5, D("32")), (D("30"), 5, D("30")), (D("50"), 5, D("40")), (D("400"), 5, D("40"))]
    out = eh.suggest(samples, 10)
    assert out["hours_per_day"] == D("9.00")  # median of 8, 6, 10, 80
    assert out["suggested_effort_h"] == D("90.00")
    assert out["overrun_factor"] == D("1.25")
    assert out["confidence"] == "medium"


async def _done(session, rid, hours, start_day=1, project=P):
    a = Assignment(
        id=uuid.uuid4(),
        resource_id=rid,
        project_id=project,
        start_at=datetime(2026, 5, start_day, tzinfo=UTC),
        end_at=datetime(2026, 5, start_day + 4, tzinfo=UTC),
        status="completed",
        planned_effort_h=D("40"),
        actual_override_h=D(hours),
    )
    session.add(a)
    return a


def _allow(monkeypatch, allowed):
    async def _ids(_s, _u):
        return allowed

    monkeypatch.setattr(eh, "accessible_project_ids", _ids)


@pytest.mark.asyncio
async def test_suggestion_falls_back_to_the_resource_type_and_respects_project_reach(monkeypatch):
    _allow(monkeypatch, None)
    async with transactional_session(disable_fks=True) as session:
        mine = Resource(id=uuid.uuid4(), code="A-1", name="A", resource_type="person")
        peer = Resource(id=uuid.uuid4(), code="A-2", name="B", resource_type="person")
        session.add_all([mine, peer])
        for i, h in enumerate(("40", "40", "50")):
            await _done(session, peer.id, h, start_day=1 + i * 6)
        await session.flush()
        out = await eh.effort_suggestion("u", session, mine.id, 5, None)
        assert out.basis == "resource_type" and out.suggested_effort_h == D("40.00")
        _allow(monkeypatch, {uuid.uuid4()})
        hidden = await eh.effort_suggestion("u", session, mine.id, 5, None)
        assert hidden.confidence == "none"
        with pytest.raises(HTTPException) as exc:
            await eh.effort_suggestion("u", session, uuid.uuid4(), 5, None)
        assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_feed_pages_with_a_cursor_and_hides_unreachable_projects(monkeypatch):
    _allow(monkeypatch, None)
    monkeypatch.setattr(eh, "FEED_LIMIT", 2)
    async with transactional_session(disable_fks=True) as session:
        r = Resource(id=uuid.uuid4(), code="F-1", name="F", resource_type="person")
        session.add(r)
        for i in range(3):
            await _done(session, r.id, "8", start_day=1 + i * 6)
        await session.flush()
        first = await eh.assignments_feed("u", session, None, None, None)
        assert len(first.rows) == 2 and first.next_cursor
        second = await eh.assignments_feed("u", session, None, first.next_cursor, None)
        assert len(second.rows) == 1 and second.next_cursor is None
        assert {x.id for x in first.rows}.isdisjoint({x.id for x in second.rows})
        assert first.rows[0].actual_h == D("8")
        _allow(monkeypatch, {uuid.uuid4()})
        assert (await eh.assignments_feed("u", session, None, None, None)).rows == []
        with pytest.raises(HTTPException) as exc:
            await eh.assignments_feed("u", session, None, "garbage", None)
        assert exc.value.status_code == 422
