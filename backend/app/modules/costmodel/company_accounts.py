# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Cost accounts a company keeps once and uses in every project.

A company account is a code and a title. A project takes it over as an ordinary
control account with the same code, linked back, so everything that works on
control accounts works on it unchanged and the same account can be compared
between projects. Amounts are shown in each project's own currency and are
never added up across currencies.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.modules.costmodel.models import CompanyCostAccount, ControlAccount
from app.modules.costmodel.schemas import (
    CompanyAccountCreate,
    CompanyAccountProjectFigures,
    CompanyAccountUpdate,
    ControlAccountCreate,
    ControlAccountResponse,
)
from app.modules.costmodel.service import CostSpineService

#: Most projects one comparison reads; each is a full cost rollup.
MAX_COMPARED = 50


def subtree(accounts: list[Any], roots: set[uuid.UUID]) -> set[uuid.UUID]:
    """The given accounts and everything under them."""
    children: dict[uuid.UUID, list[uuid.UUID]] = {}
    for account in accounts:
        if account.parent_id is not None:
            children.setdefault(account.parent_id, []).append(account.id)
    seen: set[uuid.UUID] = set()
    stack = list(roots)
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        stack.extend(children.get(current, []))
    return seen


class CompanyAccountService:
    """The company's own account list and its use in projects."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.spine = CostSpineService(session)

    async def list_accounts(self, *, include_inactive: bool = False) -> list[CompanyCostAccount]:
        stmt = select(CompanyCostAccount).order_by(CompanyCostAccount.code)
        if not include_inactive:
            stmt = stmt.where(CompanyCostAccount.is_active.is_(True))
        return list((await self.session.execute(stmt)).scalars().all())

    async def get(self, account_id: uuid.UUID) -> CompanyCostAccount:
        account = await self.session.get(CompanyCostAccount, account_id)
        if account is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.company_account_not_found", locale=get_locale()),
            )
        return account

    async def create(self, data: CompanyAccountCreate) -> CompanyCostAccount:
        taken = await self.session.execute(select(CompanyCostAccount.id).where(CompanyCostAccount.code == data.code))
        if taken.scalar_one_or_none() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=translate("errors.company_account_code_exists", locale=get_locale(), code=data.code),
            )
        account = CompanyCostAccount(code=data.code, title=data.title, is_active=True)
        self.session.add(account)
        await self.session.flush()
        await self.session.refresh(account)
        return account

    async def update(self, account_id: uuid.UUID, data: CompanyAccountUpdate) -> CompanyCostAccount:
        """Rename an account or take it out of the list; projects using it keep theirs."""
        account = await self.get(account_id)
        for field, value in data.model_dump(exclude_unset=True, exclude_none=True).items():
            setattr(account, field, value)
        await self.session.flush()
        await self.session.refresh(account)
        return account

    async def use_in_project(self, account_id: uuid.UUID, project_id: uuid.UUID) -> ControlAccountResponse:
        """Take a company account over into a project.

        A project that already carries the code keeps its account, which is
        linked rather than doubled. Asking twice changes nothing.
        """
        company = await self.get(account_id)
        if not company.is_active:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=translate("errors.company_account_inactive", locale=get_locale()),
            )
        existing = await self.spine.account_repo.get_by_project_code(project_id, company.code)
        if existing is None:
            created = await self.spine.create_account(
                ControlAccountCreate(project_id=project_id, code=company.code, title=company.title)
            )
            existing = await self.spine.account_repo.get_by_id(created.id)
        if existing.company_account_id != company.id:
            existing.company_account_id = company.id
            await self.session.flush()
            await self.session.refresh(existing)
        return ControlAccountResponse.model_validate(existing)

    async def compare(
        self, account_id: uuid.UUID, allowed: set[uuid.UUID] | None
    ) -> tuple[list[CompanyAccountProjectFigures], bool]:
        """What the account carries in each project the caller may see.

        Args:
            account_id: The company account.
            allowed: Projects the caller may access; ``None`` means every project.

        Returns:
            The figures per project, and whether more projects use the account
            than one comparison reads.
        """
        from app.modules.projects.models import Project

        await self.get(account_id)
        stmt = (
            select(ControlAccount.id, Project.id, Project.name)
            .join(Project, Project.id == ControlAccount.project_id)
            .where(ControlAccount.company_account_id == account_id, Project.status != "archived")
            .order_by(Project.name, Project.id)
        )
        if allowed is not None:
            stmt = stmt.where(Project.id.in_(allowed))
        roots: dict[uuid.UUID, set[uuid.UUID]] = {}
        names: dict[uuid.UUID, str] = {}
        for control_id, project_id, name in (await self.session.execute(stmt)).all():
            roots.setdefault(project_id, set()).add(control_id)
            names[project_id] = name
        figures = []
        for project_id in list(roots)[:MAX_COMPARED]:
            rollup = await self.spine.rollup_for_project(project_id)
            covered = subtree(rollup.accounts, roots[project_id])
            lines = [line for line in rollup.lines if line.control_account_id in covered]
            figures.append(
                CompanyAccountProjectFigures(
                    project_id=project_id,
                    project_name=names[project_id],
                    currency=rollup.currency,
                    mixed_currency=rollup.mixed_currency,
                    cost_lines=len(lines),
                    estimate=sum((line.estimate_amount for line in lines), Decimal("0")),
                    budget=sum((line.budget_planned for line in lines), Decimal("0")),
                    committed=sum((line.po_committed for line in lines), Decimal("0")),
                    actual=sum((line.claimed_to_date for line in lines), Decimal("0")),
                )
            )
        return figures, len(roots) > MAX_COMPARED
