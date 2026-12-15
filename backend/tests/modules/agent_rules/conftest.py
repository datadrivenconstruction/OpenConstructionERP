# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Fixtures for agent rule tests: a rolled-back PostgreSQL session and small record factories."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest.fixture(scope="session", autouse=True)
def _permissions_registered() -> None:
    from app.modules.agent_rules.permissions import register_agent_rules_permissions
    from app.modules.boq.permissions import register_boq_permissions
    from app.modules.changeorders.permissions import register_changeorder_permissions
    from app.modules.finance.permissions import register_finance_permissions
    from app.modules.projects.permissions import register_project_permissions
    from app.modules.rfi.permissions import register_rfi_permissions
    from app.modules.risk.permissions import register_risk_permissions
    from app.modules.submittals.permissions import register_submittals_permissions
    from app.modules.tasks.permissions import register_tasks_permissions

    for register in (
        register_agent_rules_permissions,
        register_boq_permissions,
        register_changeorder_permissions,
        register_finance_permissions,
        register_project_permissions,
        register_rfi_permissions,
        register_risk_permissions,
        register_submittals_permissions,
        register_tasks_permissions,
    ):
        register()


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session() as s:
        yield s


async def make_user(session: AsyncSession, *, role: str = "editor") -> User:
    user = User(email=f"rules-{uuid.uuid4().hex[:10]}@example.com", hashed_password="x", role=role, is_active=True)
    session.add(user)
    await session.flush()
    return user


async def make_project(session: AsyncSession, owner_id: uuid.UUID) -> Project:
    project = Project(name=f"Rules {uuid.uuid4().hex[:6]}", owner_id=owner_id, currency="EUR")
    session.add(project)
    await session.flush()
    return project


async def make_boq_lines(session: AsyncSession, project_id: uuid.UUID, rows: list[tuple[str, str, str, str]]):
    """rows: (ordinal, unit, quantity, unit_rate); returns the positions."""
    from app.modules.boq.models import BOQ, Position

    boq = BOQ(project_id=project_id, name="Main bill")
    session.add(boq)
    await session.flush()
    out = []
    for i, (ordinal, unit, qty, rate) in enumerate(rows):
        pos = Position(
            boq_id=boq.id,
            ordinal=ordinal,
            description=f"Item {ordinal}",
            unit=unit,
            quantity=qty,
            unit_rate=rate,
            sort_order=i,
        )
        session.add(pos)
        out.append(pos)
    await session.flush()
    return out


async def make_rfi(
    session: AsyncSession, project_id: uuid.UUID, user_id: uuid.UUID, *, number: str, due: str, status: str = "open"
):
    from app.modules.rfi.models import RFI

    rfi = RFI(
        project_id=project_id,
        rfi_number=number,
        subject=f"Subject {number}",
        question="?",
        raised_by=user_id,
        status=status,
        response_due_date=due,
    )
    session.add(rfi)
    await session.flush()
    return rfi


async def make_budget(session: AsyncSession, project_id: uuid.UUID, *, category: str, budget: str, forecast: str):
    from app.modules.finance.models import ProjectBudget

    line = ProjectBudget(
        project_id=project_id,
        category=category,
        original_budget=Decimal(budget),
        revised_budget=Decimal(budget),
        forecast_final=Decimal(forecast),
        currency_code="EUR",
    )
    session.add(line)
    await session.flush()
    return line
