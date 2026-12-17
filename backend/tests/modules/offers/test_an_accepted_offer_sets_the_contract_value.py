"""Accepting an offer makes its net the project's original budget, the figure change orders add to."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from app.modules.finance.models import ProjectBudget
from app.modules.offers.schemas import AcceptRequest
from tests.modules.offers.test_an_accepted_offer_awards_one_contract import _sent_offer, session  # noqa: F401

pytestmark = pytest.mark.asyncio


async def _rows(session, project_id):  # noqa: F811
    stmt = select(ProjectBudget).where(ProjectBudget.project_id == project_id)
    return list((await session.execute(stmt)).scalars().all())


async def test_the_accepted_net_becomes_the_original_budget(session) -> None:  # noqa: F811
    service, owner, project_id, _boq_id, offer_id = await _sent_offer(session)

    accepted, _, _ = await service.accept(offer_id, AcceptRequest(create_contract=False), owner)

    rows = await _rows(session, project_id)
    assert [r.category for r in rows] == ["contract"]
    net = Decimal(accepted.metadata_["baseline"]["net"])
    assert Decimal(str(rows[0].original_budget)) == net == Decimal(str(rows[0].revised_budget))


async def test_the_contract_row_replaces_the_rows_seeded_from_the_estimate(session) -> None:  # noqa: F811
    service, owner, project_id, boq_id, offer_id = await _sent_offer(session)
    session.add(
        ProjectBudget(
            project_id=project_id, category="estimate", currency_code="EUR", original_budget=Decimal("8450"),
            revised_budget=Decimal("8450"), metadata_={f"from_boq:{boq_id}": "8450", "budget_sync": "1"},
        )
    )  # fmt: skip
    await session.flush()

    await service.accept(offer_id, AcceptRequest(create_contract=False), owner)

    assert [r.category for r in await _rows(session, project_id)] == ["contract"]


async def test_a_budget_entered_by_hand_is_kept(session) -> None:  # noqa: F811
    service, owner, project_id, _boq_id, offer_id = await _sent_offer(session)
    session.add(
        ProjectBudget(
            project_id=project_id, category="labour", currency_code="EUR", original_budget=Decimal("5000"),
            revised_budget=Decimal("5000"),
        )
    )  # fmt: skip
    await session.flush()

    await service.accept(offer_id, AcceptRequest(create_contract=False), owner)

    assert [r.category for r in await _rows(session, project_id)] == ["labour"]
