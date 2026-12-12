# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The demo seed walks every status and reproduces the domain worked examples."""

from __future__ import annotations

import inspect
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import demo_enrichment
from app.modules.boq.models import BOQ, Position
from app.modules.product_specs.seed import seed_product_specs_demo
from app.modules.product_specs.service import ProductSpecService
from app.modules.product_specs.validators import register_product_specs_rules
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest.fixture(scope="module", autouse=True)
def _rules() -> None:
    register_product_specs_rules()


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session() as s:
        yield s


def test_seed_is_wired_into_demo_enrichment() -> None:
    assert "seed_product_specs_demo" in inspect.getsource(demo_enrichment.enrich_projects)


async def test_seed_walks_every_status(session: AsyncSession) -> None:
    user = User(email=f"psd-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", role="admin", is_active=True)
    session.add(user)
    await session.flush()
    project = Project(name="Demo", owner_id=user.id, currency="EUR", phase="construction")
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name="Main")
    session.add(boq)
    await session.flush()
    for i, (qty, unit) in enumerate((("1240", "m2"), ("86", "pcs"), ("1", "pcs"), ("300", "m2"))):
        session.add(Position(boq_id=boq.id, ordinal=f"01.00{i}", description="x", unit=unit, quantity=qty))
    await session.flush()

    assert await seed_product_specs_demo(session, project.id) == 4
    assert await seed_product_specs_demo(session, project.id) == 0

    svc = ProductSpecService(session)
    specs = {s.code: s for s in await svc.list_specs(project.id)}
    assert {c: s.status for c, s in specs.items()} == {
        "W-01": "approved",
        "WIN-03": "candidates",
        "AHU-01": "procured",
        "FL-01": "placeholder",
    }
    wall = specs["W-01"]
    assert wall.approved_unit_rate == Decimal("55.80")
    a, b, _c = wall.candidates
    assert a.compliance["overall"] == "pass" and b.compliance["overall"] == "fail"
    [swap, _approved] = await svc.list_events(wall.id)
    # Worked example 1: +1.60/m2 x 1,240 m2.
    assert Decimal(swap.payload["variance"]) == Decimal("1984.00")
    assert swap.payload["variance_pct"] == "2.95"

    [ahu_swap, _procured, _ahu] = await svc.list_events(specs["AHU-01"].id)
    assert Decimal(ahu_swap.payload["variance"]) == Decimal("6700.00")
    assert ahu_swap.payload["variance_pct"] == "4.80"

    exposure = (await svc.exposure(project.id))["by_currency"][0]
    # WIN-03 86 x 620.00 + FL-01 300 x 42.00
    assert exposure["unconfirmed_at_benchmark"] == Decimal("65920.0000")
    assert exposure["swap_variance"] == Decimal("8684.00")

    report = await svc.validate(project.id)
    failed = sorted({r["rule_id"] for r in report["results"] if not r["passed"]})
    # The unsourced acoustic-sealant factor on W-01 is seeded on purpose: shown, never priced.
    assert failed == [
        "product_specs.derived_unsourced",
        "product_specs.placeholder_past_stage",
        "product_specs.variance_over_threshold",
    ]
    # AHU swap +4.8 % is over the 3 % default: it waits for the client.
    assert specs["AHU-01"].client_approval == "required"
    assert specs["W-01"].client_approval is None
    # Unconfirmed specs are carried in allowances; WIN-03-B lacks its PAS 24 certificate.
    assert specs["WIN-03"].allowance_id is not None and specs["FL-01"].allowance_id is not None
    win_b = specs["WIN-03"].candidates[1]
    assert {e.evidence_type for e in win_b.evidence} == {"data sheet"}
    derived = await svc.derived(wall.id)
    assert [line["applied"] for line in derived["lines"]] == [True, True, False]
