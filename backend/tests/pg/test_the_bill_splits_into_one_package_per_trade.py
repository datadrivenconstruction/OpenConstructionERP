# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""PG: a bill is split into one draft package per trade, once, and the plan follows.

Gated by ``OE_TEST_DB=pg`` (see conftest).
"""

from __future__ import annotations

import pytest

from app.modules.tendering.service import TenderingService
from tests.pg.tender_award_fixtures import _bill, _project

pytestmark = pytest.mark.asyncio

_LINES = [
    ("s1", "01", "Earthworks", "", None),
    ("dig", "01.01", "Dig", "m3", "s1"),
    ("s2", "02", "Concrete", "", None),
    ("pour", "02.01", "Pour", "m3", "s2"),
]


async def test_split_creates_a_package_per_trade_and_is_idempotent(pg_session) -> None:
    project = await _project(pg_session)
    boq, pos = await _bill(pg_session, project, _LINES)
    svc = TenderingService(pg_session)

    created = await svc.split_boq_into_packages(project.id, boq.id)

    assert sorted(p.trade for p in created) == ["Concrete", "Earthworks"]
    assert all(p.status == "draft" and p.boq_id == boq.id for p in created)
    plan = await svc.procurement_plan(project.id, boq.id)
    assert {r["state"] for r in plan["sections"]} == {"out_to_tender"}
    assert plan["totals"]["unpackaged_section_count"] == 0
    assert await svc.split_boq_into_packages(project.id, boq.id) == []


async def test_a_cancelled_package_is_raised_again(pg_session) -> None:
    project = await _project(pg_session)
    boq, pos = await _bill(pg_session, project, _LINES)
    svc = TenderingService(pg_session)
    created = await svc.split_boq_into_packages(project.id, boq.id, section_ids=[pos["s1"].id])
    assert len(created) == 1
    created[0].status = "cancelled"
    await pg_session.flush()

    again = await svc.split_boq_into_packages(project.id, boq.id)

    assert sorted(p.trade for p in again) == ["Concrete", "Earthworks"]


async def test_the_plan_of_a_foreign_bill_is_not_found(pg_session) -> None:
    import uuid

    from fastapi import HTTPException

    project = await _project(pg_session)
    boq, _ = await _bill(pg_session, project, _LINES)

    with pytest.raises(HTTPException) as exc:
        await TenderingService(pg_session).procurement_plan(uuid.uuid4(), boq.id)
    assert exc.value.status_code == 404
