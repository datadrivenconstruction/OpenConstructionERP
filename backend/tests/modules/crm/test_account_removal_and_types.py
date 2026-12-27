# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Account type and segment, deleting accounts, and removing the seeded sample accounts."""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.crm.models import Account, CrmActivity, Lead, Opportunity, PipelineStage
from app.modules.crm.sample_data import remove_sample_crm
from app.modules.crm.schemas import AccountCreate, AccountUpdate
from app.modules.crm.seed import seed_crm_demo
from app.modules.crm.service import CrmService
from tests._pg import transactional_session


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session() as sess:
        yield sess


async def _account(session: AsyncSession, name: str, **fields: object) -> Account:
    account = Account(name=name, description="", tags=[], **fields)
    session.add(account)
    await session.flush()
    return account


async def _deal(session: AsyncSession, account_id: uuid.UUID) -> Opportunity:
    stage = (await session.execute(select(PipelineStage).limit(1))).scalar_one_or_none()
    if stage is None:
        stage = PipelineStage(code="test", name="Test", display_order=1, default_probability_percent=10)
        session.add(stage)
        await session.flush()
    deal = Opportunity(account_id=account_id, title="School roof", stage_id=stage.id)
    session.add(deal)
    await session.flush()
    return deal


async def _count(session: AsyncSession, model: type) -> int:
    return int((await session.execute(select(func.count()).select_from(model))).scalar_one())


def test_type_and_segment_take_known_codes_only() -> None:
    data = AccountCreate(name="A", account_type="municipality", market_segment="renewable_energy")
    assert (data.account_type, data.market_segment) == ("municipality", "renewable_energy")
    assert AccountUpdate(account_type="").account_type is None
    with pytest.raises(ValidationError, match="crm.account_type_known"):
        AccountCreate(name="A", account_type="martian")
    with pytest.raises(ValidationError, match="crm.market_segment_known"):
        AccountUpdate(market_segment="martian")


async def test_type_and_segment_are_stored_changed_and_cleared(session: AsyncSession) -> None:
    service = CrmService(session)
    account = await service.create_account(
        AccountCreate(name="City works", account_type="municipality", market_segment="education")
    )
    assert (account.account_type, account.market_segment) == ("municipality", "education")
    changed = await service.update_account(account.id, AccountUpdate(market_segment="healthcare"))
    assert (changed.account_type, changed.market_segment) == ("municipality", "healthcare")
    cleared = await service.update_account(account.id, AccountUpdate(account_type=None))
    assert cleared.account_type is None


async def test_an_account_in_use_is_refused_with_what_uses_it(session: AsyncSession) -> None:
    service = CrmService(session)
    account = await _account(session, "Busy client")
    await _deal(session, account.id)
    session.add_all([Lead(account_id=account.id, contact_name="A"), Lead(account_id=account.id, contact_name="B")])
    await session.flush()
    with pytest.raises(HTTPException) as refused:
        await service.delete_account(account.id)
    assert refused.value.status_code == 409
    assert refused.value.detail["holders"] == [{"kind": "opportunity", "count": 1}, {"kind": "lead", "count": 2}]
    assert await session.get(Account, account.id) is not None

    unused = await _account(session, "Typo client")
    await service.delete_account(unused.id)
    assert await session.get(Account, unused.id) is None


async def test_bulk_delete_removes_the_unused_and_reports_the_rest(session: AsyncSession) -> None:
    service = CrmService(session)
    parent = await _account(session, "Group")
    child = await _account(session, "Group north", parent_account_id=parent.id)
    busy = await _account(session, "Busy")
    await _deal(session, busy.id)
    untouched = await _account(session, "Not selected")

    result = await service.delete_accounts([parent.id, child.id, busy.id, uuid.uuid4()])
    assert set(result["deleted"]) == {parent.id, child.id}
    assert [(r["id"], r["holders"]) for r in result["refused"]] == [(busy.id, [{"kind": "opportunity", "count": 1}])]
    assert await session.get(Account, untouched.id) is not None
    assert await _count(session, Opportunity) == 1


async def test_sample_removal_takes_every_seeded_row_and_no_user_account(session: AsyncSession) -> None:
    await seed_crm_demo(session)
    mine = await _account(session, "Residential Contracting DE-001")
    mine_id, deal_id = mine.id, (await _deal(session, mine.id)).id

    assert await remove_sample_crm(session, apply=False) == {"accounts": 100, "kept": 0}
    assert await _count(session, Account) == 101
    assert await remove_sample_crm(session) == {"accounts": 100, "kept": 0}

    assert list((await session.execute(select(Account.id))).scalars()) == [mine_id]
    assert list((await session.execute(select(Opportunity.id))).scalars()) == [deal_id]
    assert (await _count(session, Lead), await _count(session, CrmActivity)) == (0, 0)
    assert await remove_sample_crm(session) == {"accounts": 0, "kept": 0}

    # The next start seeds demo data again, but not what somebody removed.
    assert (await seed_crm_demo(session))["accounts"] == 0
    assert await remove_sample_crm(session, apply=False) == {"accounts": 0, "kept": 0}


async def test_a_sample_account_somebody_works_with_is_kept(session: AsyncSession) -> None:
    await seed_crm_demo(session)
    accounts = list((await session.execute(select(Account).order_by(Account.website))).scalars())
    renamed, with_deal, with_child = accounts[0], accounts[1], accounts[2]
    renamed.name = "Our real client"
    deal_id = (await _deal(session, with_deal.id)).id
    child = await _account(session, "Real branch", parent_account_id=with_child.id)
    kept = {renamed.id, with_deal.id, with_child.id, child.id}

    result = await remove_sample_crm(session)
    assert result == {"accounts": 97, "kept": 2}
    assert set((await session.execute(select(Account.id))).scalars()) == kept
    assert await session.get(Opportunity, deal_id) is not None


async def test_sample_accounts_go_even_when_no_demo_project_is_left(session: AsyncSession) -> None:
    from app.modules.projects.service import ProjectService

    await seed_crm_demo(session)
    service = ProjectService.__new__(ProjectService)
    service.session = session
    await service.purge_demo_projects()
    assert await _count(session, Account) == 0
