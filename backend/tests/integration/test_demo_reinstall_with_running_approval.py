"""Reinstalling a demo project on which an approval is running."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.core.demo_projects import install_demo_project
from app.modules.approval_routes.models import Instance, Route
from tests._pg import transactional_session

_DEMO = "survey-riverside-yard"


@pytest.mark.asyncio
async def test_force_reinstall_drops_the_running_approval_with_the_old_project() -> None:
    async with transactional_session() as session:
        first = await install_demo_project(session, _DEMO, force_reinstall=True)
        route = Route(project_id=uuid.UUID(first["project_id"]), name="Sign-off", target_kind="document")
        session.add(route)
        await session.flush()
        instance = Instance(
            route_id=route.id, target_kind="document", target_id=uuid.uuid4(), started_at=datetime.now(UTC)
        )
        session.add(instance)
        await session.flush()
        instance_id = instance.id

        second = await install_demo_project(session, _DEMO, force_reinstall=True)

        assert second["project_id"] != first["project_id"]
        assert (await session.execute(select(Instance.id).where(Instance.id == instance_id))).first() is None
