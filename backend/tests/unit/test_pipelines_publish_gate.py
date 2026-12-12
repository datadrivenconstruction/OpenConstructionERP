"""Editing a published pipeline must re-run the structural publish gate."""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.modules.pipelines.pipeline_nodes  # noqa: F401
from app.core.pipeline.executor import GraphValidationError
from app.modules.pipelines.service import PipelineService
from tests._pg import isolated_engine

pytestmark = pytest.mark.asyncio

SAFE = {
    "nodes": [{"id": "t", "type": "trigger.manual", "params": {}}],
    "edges": [],
}
# Side-effecting export wired straight to the trigger: no gate on the path.
UNGATED = {
    "nodes": [
        {"id": "t", "type": "trigger.manual", "params": {}},
        {"id": "x", "type": "test.gate_side_effect", "params": {}},
    ],
    "edges": [{"id": "e", "source": "t", "target": "x"}],
}


@pytest.fixture(autouse=True)
def _rules() -> None:
    from app.core.pipeline.registry import NodeContext, register_node

    async def _noop(ctx: NodeContext) -> dict:
        return {"summary": "noop"}

    register_node(
        type="test.gate_side_effect",
        module="oe_pipelines",
        category="action",
        label="Side effect",
        description="Test node that mutates state.",
        runner=_noop,
        side_effecting=True,
    )
    from app.core.validation.rules import register_builtin_rules

    register_builtin_rules()


@pytest_asyncio.fixture
async def session_factory():
    async with isolated_engine() as engine:
        yield async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def test_graph_edit_of_published_pipeline_is_regated(session_factory):
    async with session_factory() as db:
        svc = PipelineService(db)
        p = await svc.create(
            name="p", description=None, project_id=None, graph=SAFE, policy={}, created_by=str(uuid.uuid4())
        )
        await svc.update(p, is_published=True)
        assert p.is_published is True
        with pytest.raises(GraphValidationError):
            await svc.update(p, graph=UNGATED)
        await db.rollback()
        await db.refresh(p)
        assert p.graph == SAFE and p.is_published is True


async def test_unpublishing_with_ungated_graph_is_allowed(session_factory):
    async with session_factory() as db:
        svc = PipelineService(db)
        p = await svc.create(
            name="p", description=None, project_id=None, graph=SAFE, policy={}, created_by=str(uuid.uuid4())
        )
        await svc.update(p, is_published=True)
        await svc.update(p, graph=UNGATED, is_published=False)
        assert p.is_published is False
