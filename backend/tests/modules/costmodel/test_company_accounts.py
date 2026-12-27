"""One company account used, linked and compared in several projects."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import AsyncIterator

import pytest
import pytest_asyncio
from fastapi import HTTPException

from app.modules.costmodel.company_accounts import CompanyAccountService
from app.modules.costmodel.models import CostLine
from app.modules.costmodel.router import list_company_accounts
from app.modules.costmodel.schemas import CompanyAccountCreate, CompanyAccountUpdate, ControlAccountCreate
from app.modules.costmodel.service import CostSpineService
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator:
    async with transactional_session() as s:
        yield s


async def _projects(session, *names: str) -> list[Project]:
    owner = User(email=f"u{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", role="editor")
    session.add(owner)
    await session.flush()
    projects = [Project(id=uuid.uuid4(), name=name, owner_id=owner.id, currency="EUR") for name in names]
    session.add_all(projects)
    await session.flush()
    return projects


async def test_an_account_is_taken_over_once_and_an_existing_code_is_linked(db_session) -> None:
    service = CompanyAccountService(db_session)
    fresh, coded = await _projects(db_session, "Fresh", "Coded")
    own = await CostSpineService(db_session).create_account(
        ControlAccountCreate(project_id=coded.id, code="K-100", title="Our shell")
    )
    company = await service.create(CompanyAccountCreate(code="K-100", title="Shell"))

    first = await service.use_in_project(company.id, fresh.id)
    again = await service.use_in_project(company.id, fresh.id)
    linked = await service.use_in_project(company.id, coded.id)

    assert (first.code, first.title, first.company_account_id) == ("K-100", "Shell", company.id)
    assert again.id == first.id
    assert (linked.id, linked.title, linked.company_account_id) == (own.id, "Our shell", company.id)


async def test_a_code_is_unique_and_a_retired_account_is_not_offered(db_session) -> None:
    service = CompanyAccountService(db_session)
    [project] = await _projects(db_session, "P")
    company = await service.create(CompanyAccountCreate(code="K-200", title="Roof"))
    with pytest.raises(HTTPException) as exc:
        await service.create(CompanyAccountCreate(code="K-200"))
    assert exc.value.status_code == 409

    await service.update(company.id, CompanyAccountUpdate(is_active=False))
    assert company.id not in {a.id for a in await service.list_accounts()}
    assert company.id in {a.id for a in await service.list_accounts(include_inactive=True)}
    with pytest.raises(HTTPException) as exc:
        await service.use_in_project(company.id, project.id)
    assert exc.value.status_code == 409


async def test_the_list_answers_with_items_and_total(db_session) -> None:
    service = CompanyAccountService(db_session)
    kept = await service.create(CompanyAccountCreate(code="K-210"))
    retired = await service.create(CompanyAccountCreate(code="K-220"))
    await service.update(retired.id, CompanyAccountUpdate(is_active=False))

    offered = await list_company_accounts(db_session, include_inactive=False)
    everything = await list_company_accounts(db_session, include_inactive=True)

    assert kept.id in {a.id for a in offered.items}
    assert retired.id not in {a.id for a in offered.items}
    assert {kept.id, retired.id} <= {a.id for a in everything.items}
    assert (offered.total, everything.total) == (len(offered.items), len(everything.items))


async def test_the_comparison_counts_sub_accounts_and_only_projects_the_caller_may_see(db_session) -> None:
    service = CompanyAccountService(db_session)
    mine, other = await _projects(db_session, "Mine", "Other")
    company = await service.create(CompanyAccountCreate(code="K-300", title="Facade"))
    for project, amounts in ((mine, ("100.10", "50.05")), (other, ("999", "1"))):
        top = await service.use_in_project(company.id, project.id)
        child = await CostSpineService(db_session).create_account(
            ControlAccountCreate(project_id=project.id, parent_id=top.id, code="K-300.1")
        )
        for index, (account, amount) in enumerate(zip((top.id, child.id), amounts, strict=True)):
            db_session.add(
                CostLine(project_id=project.id, control_account_id=account, code=f"L{index}", estimate_amount=amount)
            )
        db_session.add(CostLine(project_id=project.id, code="LX", estimate_amount="7"))
    await db_session.flush()

    figures, truncated = await service.compare(company.id, {mine.id})
    assert [(f.project_name, f.cost_lines, f.estimate, f.currency) for f in figures] == [
        ("Mine", 2, Decimal("150.15"), "EUR")
    ]
    assert truncated is False
    assert {f.project_name for f in (await service.compare(company.id, None))[0]} == {"Mine", "Other"}
    assert (await service.compare(company.id, set()))[0] == []
