"""Change impact of a requirement: articles, release state, BOQ items; other projects stay unknown."""

from __future__ import annotations

import uuid

import pytest

from app.modules.boq.models import BOQ, Position
from app.modules.requirement_spec.impact import change_impact
from app.modules.requirement_spec.models import Article, Target
from app.modules.requirement_spec.service import RequirementSpecService
from app.modules.requirements.models import Requirement, RequirementPositionLink, RequirementSet
from tests._pg import transactional_session


async def _world(session, project):
    rset = RequirementSet(id=uuid.uuid4(), project_id=project, name="S")
    session.add(rset)
    req = Requirement(
        id=uuid.uuid4(),
        requirement_set_id=rset.id,
        entity="Wall",
        attribute="fire_rating",
        constraint_type="min",
        constraint_value="90",
        unit="min",
        verification_method="test",
        source_ref="spec.pdf:3",
    )
    art = Article(id=uuid.uuid4(), project_id=project, code="WALL-01", title="Fire wall")
    boq = BOQ(id=uuid.uuid4(), project_id=project, name="B")
    pos = Position(
        id=uuid.uuid4(),
        boq_id=boq.id,
        ordinal="03.01",
        description="Fire wall EI90",
        unit="m2",
        unit_rate="55",
        total="999",
    )
    session.add_all([req, art, boq, pos])
    await session.flush()
    session.add_all(
        [
            Target(
                id=uuid.uuid4(), project_id=project, article_id=art.id, requirement_id=req.id, confirmed_by=uuid.uuid4()
            ),
            RequirementPositionLink(id=uuid.uuid4(), requirement_id=req.id, position_id=pos.id),
        ]
    )
    await session.flush()
    return req, art


@pytest.mark.asyncio
async def test_impact_lists_articles_and_boq_items_without_money():
    project = uuid.uuid4()
    async with transactional_session(disable_fks=True) as session:
        req, art = await _world(session, project)
        out = await change_impact(session, project, [req.id])
        (item,) = out["items"]
        assert item["known"] and [a["code"] for a in item["articles"]] == ["WALL-01"]
        assert item["articles"][0]["release_state"] == "none"
        assert item["boq_items"] == [{"ordinal": "03.01", "description": "Fire wall EI90", "unit": "m2"}]
        money_keys = {"unit_rate", "total", "amount", "price", "cost"}

        def _keys(node):
            if isinstance(node, dict):
                for k, v in node.items():
                    yield k
                    yield from _keys(v)
            elif isinstance(node, list):
                for v in node:
                    yield from _keys(v)

        assert money_keys.isdisjoint(_keys(item))
        assert "55" not in [str(v) for v in item["boq_items"][0].values()]
        assert out["articles_to_rerelease"] == []


@pytest.mark.asyncio
async def test_impact_marks_a_released_article_stale_once_the_requirement_changes():
    project = uuid.uuid4()
    async with transactional_session(disable_fks=True) as session:
        req, art = await _world(session, project)
        actor = uuid.uuid4()
        await RequirementSpecService(session).release_article(project, art.id, actor)
        assert (await change_impact(session, project, [req.id]))["items"][0]["articles"][0][
            "release_state"
        ] == "current"
        req.constraint_value = "120"
        await session.flush()
        out = await change_impact(session, project, [req.id])
        assert out["items"][0]["articles"][0]["release_state"] == "stale"
        assert out["articles_to_rerelease"] == ["WALL-01"]


@pytest.mark.asyncio
async def test_a_requirement_of_another_project_is_unknown_not_empty():
    project, other = uuid.uuid4(), uuid.uuid4()
    async with transactional_session(disable_fks=True) as session:
        req, _ = await _world(session, project)
        out = await change_impact(session, other, [req.id])
        assert out["items"] == [{"requirement_id": str(req.id), "known": False}]
