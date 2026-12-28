"""Demo rows of a project are priced in the currency of that project."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import select

from app.modules.projects.models import Project
from app.modules.users.models import User


async def _project(session: Any, currency: str, country: str) -> uuid.UUID:
    owner = User(email=f"c{uuid.uuid4().hex[:8]}@firm.test", hashed_password="x", role="editor")
    session.add(owner)
    await session.flush()
    project = Project(name="Plant", owner_id=owner.id, currency=currency, country_code=country)
    session.add(project)
    await session.flush()
    return project.id


@pytest.mark.asyncio
@pytest.mark.parametrize(("currency", "country"), [("USD", "US"), ("EUR", "DE")])
async def test_bid_packages_and_their_offers_use_the_project_currency(
    pg_session: Any, monkeypatch: Any, currency: str, country: str
) -> None:
    from app.core import demo_projects
    from app.modules.bid_management.models import BidAward, Bidder, BidPackage, BidSubmission
    from app.modules.bid_management.seed import seed_bid_management_demo

    async def firms(*_: Any) -> list[tuple[str, str]]:
        return [("North Works", "bids@north.example"), ("South Works", "bids@south.example")]

    monkeypatch.setattr(demo_projects, "demo_firms_for_project", firms)
    pid = await _project(pg_session, currency, country)
    await seed_bid_management_demo(pg_session, [pid])
    packages = (await pg_session.execute(select(BidPackage).where(BidPackage.project_id == pid))).scalars().all()
    ids = [p.id for p in packages]
    bidders = (await pg_session.execute(select(Bidder).where(Bidder.package_id.in_(ids)))).scalars().all()
    offers = (
        (await pg_session.execute(select(BidSubmission).where(BidSubmission.bidder_id.in_([b.id for b in bidders]))))
        .scalars()
        .all()
    )
    awards = (await pg_session.execute(select(BidAward).where(BidAward.package_id.in_(ids)))).scalars().all()
    assert packages and offers and awards
    assert {x.currency for x in [*packages, *offers, *awards]} == {currency}
    assert {b.country for b in bidders} == {country}


@pytest.mark.asyncio
async def test_neighbouring_seeds_use_the_project_currency(pg_session: Any) -> None:
    from app.modules.accommodation.models import Accommodation, Room
    from app.modules.accommodation.seed import seed_accommodation
    from app.modules.contracts.models import Contract, ProgressClaim
    from app.modules.contracts.seed import seed_contracts_demo
    from app.modules.costmodel.models import BudgetLine
    from app.modules.costmodel.seed import seed_costmodel
    from app.modules.moc.models import MoCEntry
    from app.modules.moc.seed import seed_moc
    from app.modules.subcontractors.models import SubcontractAgreement
    from app.modules.subcontractors.seed import seed_subcontractors_demo

    pid = await _project(pg_session, "USD", "US")
    await seed_contracts_demo(pg_session, [pid])
    await seed_subcontractors_demo(pg_session, project_id=pid)
    await seed_moc(pg_session, [pid])
    await seed_costmodel(pg_session, [pid])
    await seed_accommodation(pg_session, [pid])
    queries = {
        "contracts": select(Contract.currency).where(Contract.project_id == pid),
        "claims": select(ProgressClaim.currency).join(Contract).where(Contract.project_id == pid),
        "agreements": select(SubcontractAgreement.currency).where(SubcontractAgreement.project_id == pid),
        "changes": select(MoCEntry.currency).where(MoCEntry.project_id == pid),
        "budget": select(BudgetLine.currency).where(BudgetLine.project_id == pid),
        "rooms": select(Room.base_rate_currency).join(Accommodation).where(Accommodation.project_id == pid),
    }
    found = {name: set((await pg_session.execute(query)).scalars()) for name, query in queries.items()}
    assert found == dict.fromkeys(queries, {"USD"})
