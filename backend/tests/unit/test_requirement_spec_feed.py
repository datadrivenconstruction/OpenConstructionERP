"""Change feed: cursor paging without gaps or repeats, project scoping, bad cursor."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.modules.requirement_spec.feed import BadCursor, change_feed, decode_cursor
from app.modules.requirement_spec.models import Article, Release, Verification
from tests._pg import transactional_session

T0 = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)


async def _seed(session, project, n_releases=3):
    art = Article(id=uuid.uuid4(), project_id=project, code="WALL-01", title="Wall")
    session.add(art)
    await session.flush()
    for i in range(n_releases):
        session.add(
            Release(
                id=uuid.uuid4(),
                project_id=project,
                article_id=art.id,
                version_no=i + 1,
                snapshot_hash=f"h{i}",
                released_at=T0 + timedelta(minutes=i),
            )
        )
    session.add(
        Verification(
            id=uuid.uuid4(),
            project_id=project,
            article_id=art.id,
            requirement_id=uuid.uuid4(),
            outcome="pass",
            verified_at=T0 + timedelta(seconds=90),
        )
    )
    await session.flush()


@pytest.mark.asyncio
async def test_paging_by_cursor_returns_every_entry_once_in_time_order():
    project = uuid.uuid4()
    async with transactional_session(disable_fks=True) as session:
        await _seed(session, project)
        seen, cursor = [], None
        for _ in range(5):
            page = await change_feed(session, project, cursor, limit=2)
            seen += [(i["kind"], i["at"]) for i in page["items"]]
            cursor = page["next_cursor"]
            if not page["has_more"]:
                break
        assert [k for k, _ in seen] == ["release", "release", "verification", "release"]
        empty = await change_feed(session, project, cursor, limit=2)
        assert empty["items"] == [] and empty["next_cursor"] == cursor and not empty["has_more"]


@pytest.mark.asyncio
async def test_feed_is_scoped_to_the_project_and_filters_by_kind():
    project, other = uuid.uuid4(), uuid.uuid4()
    async with transactional_session(disable_fks=True) as session:
        await _seed(session, project)
        await _seed(session, other, n_releases=1)
        assert len((await change_feed(session, project))["items"]) == 4
        only = await change_feed(session, project, kinds=("verification",))
        assert [i["kind"] for i in only["items"]] == ["verification"]
        assert all(i["article_code"] == "WALL-01" for i in only["items"])


def test_a_malformed_cursor_is_rejected():
    with pytest.raises(BadCursor):
        decode_cursor("not-a-cursor")
    with pytest.raises(BadCursor):
        decode_cursor("2026-12-01T00:00:00+00:00|nope")


@pytest.mark.asyncio
async def test_recording_a_verification_publishes_a_connector_event(monkeypatch):
    from app.modules.requirement_spec import service as svc_mod
    from app.modules.requirement_spec.service import VERIFICATION_METHODS, RequirementSpecService
    from tests.unit.test_requirement_spec_impact import _world

    sent: list[tuple[str, dict]] = []
    monkeypatch.setattr(svc_mod, "publish_after_commit", lambda _s, name, data, **_k: sent.append((name, data)))
    project, actor = uuid.uuid4(), uuid.uuid4()
    async with transactional_session(disable_fks=True) as session:
        req, art = await _world(session, project)
        svc = RequirementSpecService(session)
        await svc.release_article(project, art.id, actor)
        await svc.record_verification(
            project, art.id, actor, requirement_id=req.id, method=sorted(VERIFICATION_METHODS)[0], outcome="pass"
        )
    names = [n for n, _ in sent]
    assert "requirement_spec.article.released" in names
    (data,) = [d for n, d in sent if n == "requirement_spec.verification.recorded"]
    assert data["outcome"] == "pass" and data["requirement_id"] == str(req.id)
