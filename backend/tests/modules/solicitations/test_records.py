# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Records that must not be overwritten, refused input and the ``solicitations`` rule set."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.guarantees.schemas import GuaranteeCreate
from app.modules.guarantees.service import GuaranteesService
from app.modules.projects.models import Project
from app.modules.solicitations.schemas import (
    BondCreate,
    SolicitationCreate,
)
from app.modules.solicitations.service import SolicitationsService
from app.modules.users.models import User
from tests._pg import isolated_engine

D = Decimal
TODAY = datetime.now(UTC).date()


@pytest_asyncio.fixture
async def ctx():
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            owner = User(email=f"o-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="admin")
            session.add(owner)
            await session.flush()
            yield session, owner, SolicitationsService(session)


async def _sol(svc, **kw):
    return await svc.create_solicitation(SolicitationCreate(**{"title": "Bridge", "currency": "USD", **kw}), "u")


async def _bond(svc, sol, **kw):
    data = {"solicitation_id": sol.id, "reference": f"BB-{uuid.uuid4().hex[:4]}", "currency": "USD", **kw}
    return await svc.create_bond(BondCreate(**data), "u")


async def _project(session, owner) -> Project:
    project = Project(name=f"P-{uuid.uuid4().hex[:6]}", owner_id=owner.id, currency="USD")
    session.add(project)
    await session.flush()
    return project


def _refused(err, code: int, reason: str) -> None:
    assert (err.value.status_code, err.value.detail["reason"]) == (code, reason)


# -- bonds: release and project ------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_confirmed_release_keeps_its_date_and_is_never_in_the_future(ctx) -> None:
    _, _, svc = ctx
    bond = await _bond(svc, await _sol(svc))
    with pytest.raises(HTTPException) as err:
        await svc.confirm_release(bond.id, TODAY + timedelta(days=3))
    _refused(err, 422, "date_in_future")
    assert bond.release_status == "held"
    first = TODAY - timedelta(days=9)
    await svc.confirm_release(bond.id, first)
    await svc.confirm_release(bond.id, None)
    assert bond.release_confirmed_on == first


@pytest.mark.asyncio
async def test_linking_an_award_does_not_move_the_solicitation_to_another_project(ctx) -> None:
    session, owner, svc = ctx
    home, other = await _project(session, owner), await _project(session, owner)
    sol = await _sol(svc)
    bond = await _bond(svc, sol)

    async def guarantee(project):
        data = GuaranteeCreate(
            guarantee_type="performance_bond", amount=D("5"), currency="USD", reference=uuid.uuid4().hex[:8]
        )
        return await GuaranteesService(session).create(project.id, data, "u")

    await svc.link_award(bond.id, [(await guarantee(home)).id])
    linked = list(bond.awarded_guarantee_ids)
    with pytest.raises(HTTPException) as err:
        await svc.link_award(bond.id, [(await guarantee(other)).id])
    _refused(err, 409, "filed_under_other_project")
    assert sol.project_id == home.id and bond.awarded_guarantee_ids == linked
