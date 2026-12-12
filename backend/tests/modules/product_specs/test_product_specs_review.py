# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Re-approval, unit safety, procurement gate, allowance commitment, component scope, submittal hand-off."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.allowances.models import Allowance
from app.modules.assemblies.models import Assembly, Component
from app.modules.boq.models import BOQ, Position
from app.modules.product_specs.compliance import allowance_entries
from app.modules.product_specs.schemas import (
    ApproveRequest,
    CandidateCreate,
    DerivedRule,
    ProductSpecCreate,
    ProductSpecUpdate,
    RequiredParam,
)
from app.modules.product_specs.service import ProductSpecService
from app.modules.product_specs.validators import register_product_specs_rules
from app.modules.projects.models import Project
from app.modules.supplier_catalogs.models import CatalogItem
from app.modules.users.models import User
from tests._pg import transactional_session

D = Decimal


@pytest.fixture(scope="module", autouse=True)
def _rules() -> None:
    register_product_specs_rules()


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session() as s:
        yield s


class TestAllowanceEntries:
    def test_first_commitment_is_one_drawdown(self) -> None:
        assert allowance_entries(D("0"), D("67208.00")) == [("drawdown", D("67208.00"))]

    def test_dearer_swap_draws_the_delta(self) -> None:
        assert allowance_entries(D("67208.00"), D("69192.00")) == [("drawdown", D("1984.00"))]

    def test_cheaper_swap_is_a_positive_release(self) -> None:
        assert allowance_entries(D("53320.00"), D("49450.00")) == [("release", D("3870.00"))]

    def test_no_change_no_entry(self) -> None:
        assert allowance_entries(D("10"), D("10")) == []
        assert allowance_entries(D("10"), None) == []


async def _world(session: AsyncSession, *, project_currency: str = "EUR") -> dict:
    user = User(email=f"ps-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", role="admin", is_active=True)
    session.add(user)
    await session.flush()
    project = Project(name="Review", owner_id=user.id, currency=project_currency, phase="design")
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name="Main")
    session.add(boq)
    await session.flush()
    wall = Position(boq_id=boq.id, ordinal="01", description="Wall", unit="m2", quantity="1240", unit_rate="58")
    cm = Position(boq_id=boq.id, ordinal="02", description="Trim", unit="mm", quantity="2500", unit_rate="1")
    nr = Position(boq_id=boq.id, ordinal="03", description="Doors", unit="pcs", quantity="4", unit_rate="1")
    session.add_all([wall, cm, nr])
    a = CatalogItem(sku=f"A-{uuid.uuid4().hex[:6]}", name="Board A", spec_json={"thickness": 15})
    b = CatalogItem(sku=f"B-{uuid.uuid4().hex[:6]}", name="Board B", spec_json={"thickness": 15})
    session.add_all([a, b])
    await session.flush()
    return {"user": user, "project": project, "wall": wall, "mm": cm, "pcs": nr, "a": a, "b": b}


async def _wall_spec(svc: ProductSpecService, w: dict, **kw) -> uuid.UUID:
    spec = await svc.create_spec(
        ProductSpecCreate(
            project_id=w["project"].id,
            code=kw.pop("code", "W-01"),
            name="Wall lining",
            unit="m2",
            benchmark_unit_rate=D("58.00"),
            currency="EUR",
            position_ids=[w["wall"].id],
            required_params=[RequiredParam(name="thickness", constraint="min", value="12.5", unit="mm")],
            **kw,
        ),
        str(w["user"].id),
    )
    return spec.id


async def _cand(svc: ProductSpecService, spec_id: uuid.UUID, item: CatalogItem, rate: str, ccy: str = "EUR"):
    spec = await svc.add_candidate(
        spec_id, CandidateCreate(catalog_item_id=item.id, unit_rate=D(rate), currency=ccy), str(uuid.uuid4())
    )
    return spec.candidates[-1]


async def _ledger(session: AsyncSession, spec) -> list[tuple[str, Decimal]]:
    allowance = await session.get(Allowance, spec.allowance_id)
    await session.refresh(allowance, ["drawdowns"])
    return sorted(((d.kind, D(d.amount)) for d in allowance.drawdowns), key=lambda x: (x[0], x[1]))


async def test_reapproving_the_accepted_candidate_at_the_same_rate_is_refused(session: AsyncSession) -> None:
    w = await _world(session)
    svc = ProductSpecService(session)
    uid = str(w["user"].id)
    spec_id = await _wall_spec(svc, w)
    a = await _cand(svc, spec_id, w["a"], "54.20")
    spec = await svc.approve(spec_id, ApproveRequest(candidate_id=a.id), uid)
    assert await _ledger(session, spec) == [("drawdown", D("67208.00"))]
    with pytest.raises(HTTPException) as exc:
        await svc.approve(spec_id, ApproveRequest(candidate_id=a.id, change_reason="again"), uid)
    assert exc.value.detail["code"] == "already_approved"
    assert await _ledger(session, spec) == [("drawdown", D("67208.00"))]


async def test_reapproving_with_a_new_fx_rate_is_a_rate_change(session: AsyncSession) -> None:
    w = await _world(session)
    svc = ProductSpecService(session)
    uid = str(w["user"].id)
    spec_id = await _wall_spec(svc, w)
    a = await _cand(svc, spec_id, w["a"], "50.00", "USD")
    spec = await svc.approve(spec_id, ApproveRequest(candidate_id=a.id, fx_rate=D("1.00")), uid)
    assert spec.approved_unit_rate == D("50.00")
    with pytest.raises(HTTPException) as exc:
        await svc.approve(spec_id, ApproveRequest(candidate_id=a.id, fx_rate=D("1.10")), uid)
    assert exc.value.detail["code"] == "change_reason_required"
    spec = await svc.approve(spec_id, ApproveRequest(candidate_id=a.id, fx_rate=D("1.10"), change_reason="FX"), uid)
    assert spec.approved_unit_rate == D("55.0000")
    events = await svc.list_events(spec_id)
    assert events[0].action == "rate_changed"
    # 1,240 m2 x (55.00 - 50.00) = 6,200.00, +10 % over the 3 % threshold.
    assert D(events[0].payload["variance"]) == D("6200.00")
    assert spec.client_approval == "required"
    assert a.decision == "accepted"
    assert await _ledger(session, spec) == [("drawdown", D("6200.00")), ("drawdown", D("62000.00"))]
    report = await svc.validate(w["project"].id)
    swaps = [r for r in report["results"] if r["rule_id"] == "product_specs.swap_without_variance"]
    assert all(r["passed"] for r in swaps)


async def test_a_cheaper_swap_releases_back_and_an_overcommitment_warns(session: AsyncSession) -> None:
    w = await _world(session)
    svc = ProductSpecService(session)
    uid = str(w["user"].id)
    spec_id = await _wall_spec(svc, w)
    a = await _cand(svc, spec_id, w["a"], "60.00")
    b = await _cand(svc, spec_id, w["b"], "54.20")
    spec = await svc.approve(spec_id, ApproveRequest(candidate_id=a.id), uid)
    # 1,240 x 60.00 = 74,400.00 committed against 71,920.00 held: over-commitment warns.
    report = await svc.validate(w["project"].id)
    over = [r for r in report["results"] if r["rule_id"] == "product_specs.commitment_over_allowance"]
    assert over and not over[0]["passed"] and over[0]["severity"] == "warning"
    spec = await svc.approve(spec_id, ApproveRequest(candidate_id=b.id, change_reason="Cheaper"), uid)
    assert await _ledger(session, spec) == [("drawdown", D("74400.00")), ("release", D("7192.00"))]
    exposure = await svc.exposure(w["project"].id)
    eur = exposure["by_currency"][0]
    assert eur["allowance_held"] == D("71920.00")
    assert eur["allowance_drawn"] == D("67208.00")
    report = await svc.validate(w["project"].id)
    over = [r for r in report["results"] if r["rule_id"] == "product_specs.commitment_over_allowance"]
    assert all(r["passed"] for r in over)


async def test_a_position_in_another_unit_is_refused_unless_exactly_convertible(session: AsyncSession) -> None:
    w = await _world(session)
    svc = ProductSpecService(session)
    spec = await svc.create_spec(
        ProductSpecCreate(project_id=w["project"].id, code="T-01", name="Trim", unit="m", currency="EUR"),
        str(w["user"].id),
    )
    with pytest.raises(HTTPException) as exc:
        await svc.link_positions(spec, [w["pcs"].id])
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "unit_mismatch"
    await svc.link_positions(spec, [w["mm"].id])
    assert (await svc._quantities([spec]))[spec.id] == D("2.5")


async def test_mixed_units_are_never_summed(session: AsyncSession) -> None:
    w = await _world(session)
    svc = ProductSpecService(session)
    spec_id = await _wall_spec(svc, w)
    spec = await svc.update_spec(spec_id, ProductSpecUpdate(unit="pcs"))
    assert (await svc._quantities([spec]))[spec.id] == D("0")


async def test_procurement_waits_for_the_client(session: AsyncSession) -> None:
    w = await _world(session)
    svc = ProductSpecService(session)
    uid = str(w["user"].id)
    spec_id = await _wall_spec(svc, w, spec_type="proprietary")
    a = await _cand(svc, spec_id, w["a"], "54.20")
    spec = await svc.approve(spec_id, ApproveRequest(candidate_id=a.id), uid)
    assert spec.client_approval == "required"
    with pytest.raises(HTTPException) as exc:
        await svc.mark_procured(spec_id, uid)
    assert exc.value.detail["code"] == "client_approval_pending"
    await svc.client_approve(spec_id, "CL-12", uid)
    assert (await svc.mark_procured(spec_id, uid)).status == "procured"


async def test_derived_rules_only_reference_visible_components(session: AsyncSession) -> None:
    w = await _world(session)
    svc = ProductSpecService(session)
    other_owner = User(email=f"o-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", role="editor")
    session.add(other_owner)
    await session.flush()
    other_project = Project(name="Other", owner_id=other_owner.id, currency="EUR")
    session.add(other_project)
    await session.flush()
    foreign = Assembly(code=f"F-{uuid.uuid4().hex[:6]}", name="Theirs", unit="m2", owner_id=other_owner.id)
    mine = Assembly(code=f"M-{uuid.uuid4().hex[:6]}", name="Ours", unit="m2", project_id=w["project"].id)
    session.add_all([foreign, mine])
    await session.flush()
    fc = Component(assembly_id=foreign.id, description="Secret", unit="pcs", quantity="3", factor="3")
    mc = Component(assembly_id=mine.id, description="Screws", unit="pcs", quantity="12", factor="12")
    session.add_all([fc, mc])
    await session.flush()
    spec_id = await _wall_spec(svc, w)
    with pytest.raises(HTTPException) as exc:
        await svc.update_spec(
            spec_id, ProductSpecUpdate(derived_rules=[DerivedRule(derived_code="S", component_id=fc.id)])
        )
    assert exc.value.status_code == 404
    spec = await svc.update_spec(
        spec_id, ProductSpecUpdate(derived_rules=[DerivedRule(derived_code="S", component_id=mc.id)])
    )
    assert spec.derived_rules[0]["description"] == "Screws"


async def test_create_from_a_position_takes_the_project_currency(session: AsyncSession) -> None:
    w = await _world(session, project_currency="GBP")
    svc = ProductSpecService(session)
    spec = await svc.create_spec(
        ProductSpecCreate(project_id=w["project"].id, code="P-01", name="x", unit="m2", position_ids=[w["wall"].id]),
        str(w["user"].id),
    )
    assert spec.currency == "GBP"


async def test_send_for_approval_creates_and_links_a_submittal(session: AsyncSession) -> None:
    w = await _world(session)
    svc = ProductSpecService(session)
    uid = str(w["user"].id)
    spec_id = await _wall_spec(svc, w)
    a = await _cand(svc, spec_id, w["a"], "54.20")
    spec = await svc.send_for_approval(spec_id, a.id, uid)
    assert spec.submittal_id is not None
    from app.modules.submittals.models import Submittal

    sub = await session.get(Submittal, spec.submittal_id)
    assert sub.project_id == w["project"].id and sub.submittal_type == "product_data"
    assert "W-01" in sub.title
    with pytest.raises(HTTPException) as exc:
        await svc.send_for_approval(spec_id, a.id, uid)
    assert exc.value.status_code == 409
