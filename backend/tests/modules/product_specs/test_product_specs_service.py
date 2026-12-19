# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Product-spec service against PostgreSQL: approval flow, history, exposure, derived items."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.assemblies.models import Assembly, Component
from app.modules.bim_hub.models import BIMElement, BIMModel, BOQElementLink
from app.modules.boq.models import BOQ, Position
from app.modules.product_specs.schemas import ApproveRequest, CandidateCreate, ProductSpecCreate, RequiredParam
from app.modules.product_specs.service import ProductSpecService
from app.modules.product_specs.validators import register_product_specs_rules
from app.modules.projects.models import Project
from app.modules.supplier_catalogs.models import CatalogItem
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest.fixture(scope="module", autouse=True)
def _rules() -> None:
    register_product_specs_rules()


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session() as s:
        yield s


async def _setup(session: AsyncSession) -> dict:
    user = User(email=f"ps-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", role="admin", is_active=True)
    session.add(user)
    await session.flush()
    project = Project(name="Board test", owner_id=user.id, currency="EUR", phase="construction")
    session.add(project)
    await session.flush()
    assembly = Assembly(code=f"A-{uuid.uuid4().hex[:6]}", name="Drywall", unit="m2", is_template=False)
    session.add(assembly)
    await session.flush()
    comp = Component(
        assembly_id=assembly.id, description="Screws", unit="pcs", quantity="12", quantity_formula="area*12"
    )
    session.add(comp)
    boq = BOQ(project_id=project.id, name="Main")
    session.add(boq)
    await session.flush()
    pos = Position(
        boq_id=boq.id,
        ordinal="01.001",
        description="Partition board",
        unit="m2",
        quantity="420",
        unit_rate="18.40",
        total="7728",
        metadata_={"assembly_id": str(assembly.id)},
    )
    session.add(pos)
    model = BIMModel(project_id=project.id, name="Arch")
    session.add(model)
    await session.flush()
    element = BIMElement(model_id=model.id, stable_id="W-1", element_type="Wall")
    session.add(element)
    await session.flush()
    session.add(BOQElementLink(boq_position_id=pos.id, bim_element_id=element.id))
    good = CatalogItem(
        sku=f"GB-{uuid.uuid4().hex[:6]}", name="Board 15", spec_json={"thickness": 15, "fire_rating": "EI60"}
    )
    thin = CatalogItem(
        sku=f"GB-{uuid.uuid4().hex[:6]}", name="Board 9.5", spec_json={"thickness": 9.5, "fire_rating": "EI30"}
    )
    other = CatalogItem(sku=f"GB-{uuid.uuid4().hex[:6]}", name="Board 12.5", spec_json={"thickness": 12.5})
    session.add_all([good, thin, other])
    await session.flush()
    return {
        "user": user,
        "project": project,
        "pos": pos,
        "element": element,
        "good": good,
        "thin": thin,
        "other": other,
        "comp": comp,
    }


async def _spec(svc: ProductSpecService, t: dict) -> uuid.UUID:
    spec = await svc.create_spec(
        ProductSpecCreate(
            project_id=t["project"].id,
            code="GB-01",
            name="Gypsum board",
            unit="m2",
            required_params=[
                RequiredParam(name="thickness", constraint="min", value="12.5", unit="mm"),
                RequiredParam(name="fire_rating", constraint="in", value=["EI30", "EI60"]),
            ],
            benchmark_unit_rate=Decimal("18.40"),
            currency="eur",
            position_ids=[t["pos"].id],
        ),
        str(t["user"].id),
    )
    return spec.id


async def test_approval_flow_keeps_history(session: AsyncSession) -> None:
    t = await _setup(session)
    svc = ProductSpecService(session)
    spec_id = await _spec(svc, t)
    uid = str(t["user"].id)
    proposer = str(uuid.uuid4())

    spec = await svc.add_candidate(
        spec_id, CandidateCreate(catalog_item_id=t["good"].id, unit_rate=Decimal("19.10")), proposer
    )
    spec = await svc.add_candidate(
        spec_id, CandidateCreate(catalog_item_id=t["thin"].id, unit_rate=Decimal("14.00")), proposer
    )
    assert spec.status == "candidates"
    good, thin = spec.candidates
    assert good.compliance["overall"] == "pass" and thin.compliance["overall"] == "fail"
    assert good.currency == "EUR"

    with pytest.raises(HTTPException) as exc:
        await svc.approve(spec_id, ApproveRequest(candidate_id=thin.id), uid)
    assert exc.value.detail["code"] == "override_required"

    spec = await svc.approve(spec_id, ApproveRequest(candidate_id=good.id), uid)
    assert (spec.status, spec.approved_item_id, spec.approved_unit_rate) == ("approved", t["good"].id, Decimal("19.10"))

    with pytest.raises(HTTPException) as exc:
        await svc.approve(spec_id, ApproveRequest(candidate_id=thin.id, override_reason="ok"), uid)
    assert exc.value.detail["code"] == "change_reason_required"

    spec = await svc.approve(
        spec_id, ApproveRequest(candidate_id=thin.id, override_reason="Lining only", change_reason="Stock out"), uid
    )
    assert spec.approved_item_id == t["thin"].id and good.decision == "rejected"
    events = await svc.list_events(spec_id)
    assert [e.action for e in events] == ["supplier_changed", "approved"]
    assert events[0].from_item_id == t["good"].id
    # 420 m2 x (14.00 - 19.10) = -2142.00; -26.70 % of the replaced rate.
    assert Decimal(events[0].payload["variance"]) == Decimal("-2142.00")
    assert events[0].payload["variance_pct"] == "-26.70"

    report = await svc.validate(t["project"].id)
    failed = {r["rule_id"] for r in report["results"] if not r["passed"]}
    # Override on record: the non-compliant approval is accepted, nothing else fails.
    assert "product_specs.noncompliant_approval" not in failed
    assert "product_specs.unlinked_spec" not in failed

    assert spec.client_approval == "required"
    await svc.client_approve(spec_id, "Client letter 7", uid)
    spec = await svc.mark_procured(spec_id, uid)
    with pytest.raises(HTTPException) as exc:
        await svc.approve(spec_id, ApproveRequest(candidate_id=good.id), uid)
    assert exc.value.detail["code"] == "candidate_rejected"

    own = await svc.add_candidate(spec_id, CandidateCreate(catalog_item_id=t["other"].id), uid)
    mine = own.candidates[-1]
    with pytest.raises(HTTPException) as exc:
        await svc.approve(spec_id, ApproveRequest(candidate_id=mine.id, change_reason="x", override_reason="x"), uid)
    assert exc.value.detail["code"] == "self_approval"


async def test_exposure_and_placeholder_rule(session: AsyncSession) -> None:
    t = await _setup(session)
    svc = ProductSpecService(session)
    await _spec(svc, t)
    exposure = await svc.exposure(t["project"].id)
    eur = exposure["by_currency"][0]
    assert eur["currency"] == "EUR" and eur["unconfirmed_at_benchmark"] == Decimal("7728.0000")
    assert exposure["status_counts"]["placeholder"] == 1

    report = await svc.validate(t["project"].id)
    failed = {r["rule_id"] for r in report["results"] if not r["passed"]}
    assert "product_specs.placeholder_past_stage" in failed


async def test_derived_items_and_reverse(session: AsyncSession) -> None:
    t = await _setup(session)
    svc = ProductSpecService(session)
    await _spec(svc, t)
    derived = await svc.derived_items(t["element"].id)
    [pos] = derived.positions
    assert pos.spec_codes == ["GB-01"]
    assert [(c.description, c.quantity_formula) for c in pos.components] == [("Screws", "area*12")]

    by_pos = await svc.parent_elements_for_positions([t["pos"].id])
    assert by_pos["stable_ids"] == ["W-1"]
    by_comp = await svc.parent_elements_for_component(t["project"].id, t["comp"].id)
    assert by_comp["element_ids"] == [t["element"].id]


async def test_swap_after_procurement_keeps_the_procured_status(session: AsyncSession) -> None:
    """A supplier swap on an ordered spec must not turn it back into a plain approved one."""
    t = await _setup(session)
    svc = ProductSpecService(session)
    spec_id = await _spec(svc, t)
    uid = str(t["user"].id)
    a = (
        await svc.add_candidate(
            spec_id, CandidateCreate(catalog_item_id=t["good"].id, unit_rate=Decimal("19.10")), None
        )
    ).candidates[-1]
    await svc.approve(spec_id, ApproveRequest(candidate_id=a.id), uid)
    await svc.mark_procured(spec_id, uid)
    b = (
        await svc.add_candidate(
            spec_id, CandidateCreate(catalog_item_id=t["other"].id, unit_rate=Decimal("19.50")), None
        )
    ).candidates[-1]
    spec = await svc.approve(
        spec_id, ApproveRequest(candidate_id=b.id, override_reason="Unverified", change_reason="Lead time"), uid
    )
    assert spec.status == "procured"
    with pytest.raises(HTTPException) as exc:
        await svc.delete_spec(spec_id)
    assert exc.value.status_code == 409


async def test_history_rows_are_never_rewritten_by_later_swaps(session: AsyncSession) -> None:
    t = await _setup(session)
    svc = ProductSpecService(session)
    spec_id = await _spec(svc, t)
    uid = str(t["user"].id)
    cands = []
    for key, rate in (("good", "19.10"), ("other", "19.50")):
        spec = await svc.add_candidate(
            spec_id, CandidateCreate(catalog_item_id=t[key].id, unit_rate=Decimal(rate)), None
        )
        cands.append(spec.candidates[-1])
    await svc.approve(spec_id, ApproveRequest(candidate_id=cands[0].id), uid)
    [first] = await svc.list_events(spec_id)
    frozen = (first.id, first.action, first.to_item_id, first.unit_rate, dict(first.payload), first.created_at)
    await svc.approve(
        spec_id, ApproveRequest(candidate_id=cands[1].id, override_reason="Unverified", change_reason="Price"), uid
    )
    events = {e.id: e for e in await svc.list_events(spec_id)}
    old = events[first.id]
    assert (old.id, old.action, old.to_item_id, old.unit_rate, dict(old.payload), old.created_at) == frozen
    assert len(events) == 2
    assert Decimal(next(e for e in events.values() if e.action == "supplier_changed").payload["variance"]) == Decimal(
        "168.00"
    )


async def test_exposure_is_per_project_and_per_currency(session: AsyncSession) -> None:
    t = await _setup(session)
    svc = ProductSpecService(session)
    await _spec(svc, t)
    usd = await svc.create_spec(
        ProductSpecCreate(
            project_id=t["project"].id,
            code="USD-01",
            name="Imported board",
            unit="m2",
            required_params=[RequiredParam(name="thickness", constraint="min", value="1")],
            benchmark_unit_rate=Decimal("0.10"),
            currency="usd",
            position_ids=[t["pos"].id],
        ),
        str(t["user"].id),
    )
    assert usd.currency == "USD"
    by_ccy = {b["currency"]: b for b in (await svc.exposure(t["project"].id))["by_currency"]}
    assert by_ccy["EUR"]["unconfirmed_at_benchmark"] == Decimal("7728.0000")
    assert by_ccy["USD"]["unconfirmed_at_benchmark"] == Decimal("42.0000")
    other = await _setup(session)
    assert (await svc.exposure(other["project"].id))["by_currency"] == []
    assert await svc.list_specs(other["project"].id) == []


async def test_a_position_of_another_project_cannot_be_linked(session: AsyncSession) -> None:
    t = await _setup(session)
    other = await _setup(session)
    svc = ProductSpecService(session)
    spec_id = await _spec(svc, t)
    spec = await svc.get_spec(spec_id)
    with pytest.raises(HTTPException) as exc:
        await svc.link_positions(spec, [other["pos"].id])
    assert exc.value.status_code == 400


async def test_duplicate_code_in_a_project_is_refused_but_allowed_in_another(session: AsyncSession) -> None:
    t = await _setup(session)
    other = await _setup(session)
    svc = ProductSpecService(session)
    await _spec(svc, t)
    with pytest.raises(HTTPException) as exc:
        await _spec(svc, t)
    assert exc.value.status_code == 409
    await _spec(svc, other)
