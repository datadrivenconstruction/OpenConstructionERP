# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A carbon activity can be booked only on a project its author can open."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.modules.carbon import lifecycle_router as routes
from app.modules.carbon.lifecycle_service import CarbonLifecycleService
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest.mark.asyncio
async def test_activities_stay_in_the_projects_of_their_author() -> None:
    async with transactional_session() as session:
        users = [
            User(email=f"{n}-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="editor") for n in "ab"
        ]
        session.add_all(users)
        await session.flush()
        owner, outsider = (str(u.id) for u in users)
        project = Project(name="Site", owner_id=users[0].id)
        session.add(project)
        await session.flush()
        svc = CarbonLifecycleService(session)
        fields = {"reporting_year": 2026, "scope": 2, "activity_amount": Decimal("10"), "emission_factor": Decimal("1")}
        body = routes.ActivityIn(**fields, project_id=project.id)
        invoice = routes.InvoiceIn(
            project_id=project.id, carrier="electricity", amount=Decimal("5"), unit="kWh", period="2026-03"
        )
        confirm = routes.ConfirmIn(project_id=project.id)
        for call in (
            routes.create_activity(body, outsider, session, None, svc),
            routes.activity_from_invoice(invoice, outsider, session, None, svc),
            routes.confirm_activity(uuid.uuid4(), confirm, outsider, session, None, svc),
        ):
            with pytest.raises(HTTPException) as err:
                await call
            assert err.value.status_code == 404
        assert (await routes.create_activity(body, owner, session, None, svc)).project_id == project.id
        # Company-level activities need no project.
        assert (await routes.create_activity(routes.ActivityIn(**fields), outsider, session, None, svc)).id
