# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The DOMAIN.md worked examples: pure maths first, then the service against PostgreSQL."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import date, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.validation.engine import ValidationContext
from app.modules.allowances.models import Allowance
from app.modules.boq.models import BOQ, Position
from app.modules.product_specs import validators as v
from app.modules.product_specs.compliance import (
    ApprovalError,
    check_approval,
    convert_rate,
    derived_lines,
    missing_evidence,
    needs_client_approval,
)
from app.modules.product_specs.schemas import (
    ApproveRequest,
    CandidateCreate,
    DerivedRule,
    EvidenceCreate,
    ProductSpecCreate,
    ProductSpecSettings,
    ProductSpecUpdate,
    RequiredParam,
)
from app.modules.product_specs.service import ProductSpecService
from app.modules.projects.models import Project
from app.modules.supplier_catalogs.models import CatalogItem
from app.modules.users.models import User
from tests._pg import transactional_session

TODAY = date(2026, 12, 12)


# ── Pure maths from the worked examples ─────────────────────────────────────


def test_example1_derived_screws_and_tape_from_1240_m2() -> None:
    rules = [
        {"derived_code": "SCREW", "basis": "per_m2", "factor": "5.2", "source": "fixing guide"},
        {"derived_code": "TAPE", "basis": "per_m2", "factor": "1.4", "source": "fixing guide"},
        {"derived_code": "SEAL", "basis": "per_m2", "factor": "0.35", "source": ""},
    ]
    screws, tape, seal = derived_lines(rules, Decimal("1240"))
    assert Decimal(screws["quantity"]) == Decimal("6448")
    assert Decimal(tape["quantity"]) == Decimal("1736")
    assert seal["applied"] is False and seal["quantity"] is None


def test_example2_window_perimeter_sealant_and_fixings() -> None:
    sealant, fixings = derived_lines(
        [
            {"derived_code": "SEAL", "basis": "per_perimeter", "factor": "4.9", "source": "s"},
            {"derived_code": "FIX", "basis": "per_piece", "factor": "8", "source": "s"},
        ],
        Decimal("86"),
    )
    assert Decimal(sealant["quantity"]) == Decimal("421.4")
    assert Decimal(fixings["quantity"]) == Decimal("688")


def test_waste_is_added_on_top_of_the_factor() -> None:
    [line] = derived_lines([{"derived_code": "X", "factor": "2", "waste_pct": "10", "source": "s"}], Decimal("100"))
    assert Decimal(line["quantity"]) == Decimal("220")


def test_example3_ahu_swap_over_threshold_needs_client_approval() -> None:
    pct = ((Decimal("146200") - Decimal("139500")) / Decimal("139500") * 100).quantize(Decimal("0.01"))
    assert pct == Decimal("4.80")
    assert needs_client_approval("performance", pct, Decimal("3")) is True


def test_example1_swap_below_threshold_is_warning_free() -> None:
    pct = ((Decimal("55.80") - Decimal("54.20")) / Decimal("54.20") * 100).quantize(Decimal("0.01"))
    assert needs_client_approval("performance", pct, Decimal("5")) is False
    assert needs_client_approval("proprietary", None, Decimal("5")) is True


def test_missing_and_expired_evidence() -> None:
    params = [
        {"name": "rw", "evidence_type": "test report", "mandatory": True},
        {"name": "fire", "evidence_type": "CE DoP", "mandatory": True},
        {"name": "colour", "evidence_type": "data sheet", "mandatory": False},
    ]
    evidence = [
        {"evidence_type": "test report", "valid_until": TODAY + timedelta(days=1)},
        {"evidence_type": "ce dop", "valid_until": (TODAY - timedelta(days=1)).isoformat()},
    ]
    assert missing_evidence(params, evidence, TODAY) == ["ce dop"]
    renewed = [evidence[0], {"evidence_type": "CE DoP", "valid_until": None}]
    assert missing_evidence(params, renewed, TODAY) == []


def test_missing_evidence_needs_override_reason() -> None:
    kwargs = {
        "spec_status": "candidates",
        "compliance_overall": "pass",
        "candidate_decision": "pending",
        "change_reason": None,
        "is_supplier_change": False,
        "missing_evidence": ["ce dop"],
    }
    with pytest.raises(ApprovalError) as exc:
        check_approval(override_reason=None, **kwargs)
    assert exc.value.code == "evidence_missing"
    check_approval(override_reason="DoP requested, test report on file", **kwargs)


def test_performance_spec_without_params_cannot_be_approved() -> None:
    with pytest.raises(ApprovalError) as exc:
        check_approval(
            spec_status="candidates",
            compliance_overall="pass",
            candidate_decision="pending",
            override_reason=None,
            change_reason=None,
            is_supplier_change=False,
            spec_type="performance",
            mandatory_param_count=0,
        )
    assert exc.value.code == "performance_without_params"


def test_convert_rate_keeps_four_places() -> None:
    assert convert_rate(Decimal("575.00"), Decimal("1.1712")) == Decimal("673.4400")
    assert convert_rate(None, Decimal("1.1")) is None


def test_update_refuses_explicit_null_on_required_fields() -> None:
    with pytest.raises(ValidationError):
        ProductSpecUpdate.model_validate({"name": None})
    with pytest.raises(ValidationError):
        ProductSpecUpdate.model_validate({"unit": None})
    assert ProductSpecUpdate.model_validate({"notes": None}).notes is None


def test_derived_rule_without_source_validates_but_is_flagged() -> None:
    rule = DerivedRule(derived_code="X", factor=Decimal("1"))
    assert rule.source == ""


async def test_pack_neutrality_rule_is_silent_without_a_pack_policy() -> None:
    ctx = ValidationContext(data={"specs": [{"id": "1", "code": "B", "spec_type": "proprietary"}]})
    assert await v.PackNeutralityRule().validate(ctx) == []


async def test_pack_neutrality_rule_uses_the_pack_rule_id_on_public_projects() -> None:
    policy = {"rule_id": "xx.neutral", "severity": "error", "public_only": True, "message_key": "xx.key"}
    specs = [{"id": "1", "code": "B", "spec_type": "proprietary"}, {"id": "2", "code": "C", "spec_type": "performance"}]
    data = {"specs": specs, "neutrality_policy": policy}
    assert await v.PackNeutralityRule().validate(ValidationContext(data=data)) == []
    [res] = await v.PackNeutralityRule().validate(ValidationContext(data={**data, "public_procurement": True}))
    assert res.rule_id == "xx.neutral" and not res.passed and res.element_ref == "1"
    assert res.details["message_key"] == "xx.key"


class _Pack:
    def __init__(self, country: str, policy: dict | None) -> None:
        self.market_country_code = country
        self.metadata = {"product_specs": {"neutrality_rule": policy}} if policy else {}


def test_the_neutrality_rule_follows_the_project_market_not_the_install() -> None:
    policy = {"rule_id": "de.vob_a7_neutrality", "message_key": "product_specs.pack.de_vob_a7.message"}
    de = _Pack("DE", policy)
    assert v.neutrality_policy_of(de, "DE") == policy
    assert v.neutrality_policy_of(de, "US") is None
    assert v.neutrality_policy_of(de, None) == policy
    assert v.neutrality_policy_of(None, "DE") is None


def test_the_german_pack_names_i18n_keys_not_sentences() -> None:
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[4]
    src = (root / "packs/germany-de/src/openconstructionerp_germany_de/manifest.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    rules = [
        ast.literal_eval(value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Dict)
        for key, value in zip(node.keys, node.values, strict=True)
        if isinstance(key, ast.Constant) and key.value == "neutrality_rule"
    ]
    assert rules, "the German pack declares a neutrality rule"
    [rule] = rules
    assert "message" not in rule and "suggestion" not in rule
    assert rule["message_key"].startswith("product_specs.pack.") and rule["suggestion_key"].startswith(
        "product_specs.pack."
    )


async def test_unsourced_derived_and_missing_allowance_rules() -> None:
    specs = [
        {
            "id": "1",
            "code": "W-01",
            "status": "placeholder",
            "position_count": 1,
            "allowance_id": None,
            "derived_rules": [{"derived_code": "SEAL", "source": ""}],
        }
    ]
    ctx = ValidationContext(data={"specs": specs})
    [derived] = await v.DerivedUnsourcedRule().validate(ctx)
    [allowance] = await v.UnconfirmedNotInAllowanceRule().validate(ctx)
    assert not derived.passed and not allowance.passed


async def test_swap_without_reason_is_an_error() -> None:
    ctx = ValidationContext(data={"swaps": [{"spec_id": "1", "code": "W-01", "variance": "10", "reason": ""}]})
    [res] = await v.SwapWithoutVarianceRule().validate(ctx)
    assert not res.passed


# ── Service against PostgreSQL ──────────────────────────────────────────────


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session() as s:
        yield s


async def _wall(session: AsyncSession, *, currency: str = "EUR") -> dict:
    """Worked example 1: wall W-01, 1,240 m2 at a 58.00 benchmark."""
    user = User(email=f"ps-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", role="admin", is_active=True)
    session.add(user)
    await session.flush()
    project = Project(name="W-01", owner_id=user.id, currency=currency, phase="design")
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name="Main")
    session.add(boq)
    await session.flush()
    pos = Position(boq_id=boq.id, ordinal="01", description="Wall", unit="m2", quantity="1240", unit_rate="58")
    session.add(pos)
    items = {
        k: CatalogItem(sku=f"W-{k}-{uuid.uuid4().hex[:6]}", name=k, spec_json=spec)
        for k, spec in {
            "A": {"rw": 52},
            "B": {"rw": 45},
            "C": {"rw": 50},
        }.items()
    }
    session.add_all(items.values())
    await session.flush()
    svc = ProductSpecService(session)
    spec = await svc.create_spec(
        ProductSpecCreate(
            project_id=project.id,
            code="W-01",
            name="Partition wall",
            unit="m2",
            required_params=[
                RequiredParam(name="rw", constraint="min", value=47, unit="", evidence_type="test report")
            ],
            benchmark_unit_rate=Decimal("58.00"),
            currency=currency,
            position_ids=[pos.id],
            derived_rules=[
                DerivedRule(derived_code="SCREW", basis="per_m2", factor=Decimal("5.2"), source="guide"),
            ],
        ),
        str(user.id),
    )
    return {"svc": svc, "spec": spec, "user": str(user.id), "items": items, "project": project}


async def _cand(t: dict, key: str, rate: str, currency: str | None = None, evidence: bool = True):
    svc, spec = t["svc"], t["spec"]
    spec = await svc.add_candidate(
        spec.id,
        CandidateCreate(catalog_item_id=t["items"][key].id, unit_rate=Decimal(rate), currency=currency),
        None,
    )
    cand = spec.candidates[-1]
    if evidence:
        await svc.add_evidence(spec.id, cand.id, EvidenceCreate(evidence_type="test report", ref="TR-1"), None)
    return cand


async def test_example1_allowance_drawdown_and_swap(session: AsyncSession) -> None:
    t = await _wall(session)
    svc, spec = t["svc"], t["spec"]
    allowance = await session.get(Allowance, spec.allowance_id)
    assert allowance.held_amount == Decimal("71920.00")
    a = await _cand(t, "A", "54.20")
    await svc.approve(spec.id, ApproveRequest(candidate_id=a.id), t["user"])
    drawn = sum(d.amount for d in allowance.drawdowns)
    assert drawn == Decimal("67208.00")
    assert allowance.held_amount - drawn == Decimal("4712.00")
    assert spec.client_approval is None
    derived = await svc.derived(spec.id)
    assert Decimal(derived["lines"][0]["quantity"]) == Decimal("6448")

    c = await _cand(t, "C", "55.80")
    await svc.approve(spec.id, ApproveRequest(candidate_id=c.id, change_reason="Lead time"), t["user"])
    [swap] = [e for e in await svc.list_events(spec.id) if e.action == "supplier_changed"]
    assert Decimal(swap.payload["variance"]) == Decimal("1984.00")
    assert spec.client_approval is None  # 2.95 % under the 3 % default


async def test_approval_without_evidence_needs_override(session: AsyncSession) -> None:
    t = await _wall(session)
    a = await _cand(t, "A", "54.20", evidence=False)
    with pytest.raises(HTTPException) as exc:
        await t["svc"].approve(t["spec"].id, ApproveRequest(candidate_id=a.id), t["user"])
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "evidence_missing"


async def test_foreign_currency_candidate_needs_an_explicit_fx_rate(session: AsyncSession) -> None:
    t = await _wall(session)
    svc, spec = t["svc"], t["spec"]
    a = await _cand(t, "A", "50.00", currency="USD")
    with pytest.raises(HTTPException) as exc:
        await svc.approve(spec.id, ApproveRequest(candidate_id=a.id), t["user"])
    assert exc.value.detail["code"] == "fx_rate_required"
    await svc.approve(spec.id, ApproveRequest(candidate_id=a.id, fx_rate=Decimal("0.92")), t["user"])
    assert spec.approved_unit_rate == Decimal("46.0000")
    [event] = await svc.list_events(spec.id)
    assert event.payload["fx_rate"] == "0.92" and event.payload["fx_from"] == "USD"


async def test_swap_over_project_threshold_waits_for_client(session: AsyncSession) -> None:
    t = await _wall(session)
    svc, spec = t["svc"], t["spec"]
    await svc.save_settings(t["project"].id, ProductSpecSettings(client_approval_threshold_pct=Decimal("1")))
    a = await _cand(t, "A", "54.20")
    await svc.approve(spec.id, ApproveRequest(candidate_id=a.id), t["user"])
    c = await _cand(t, "C", "55.80")
    await svc.approve(spec.id, ApproveRequest(candidate_id=c.id, change_reason="Lead time"), t["user"])
    assert spec.client_approval == "required"
    await svc.client_approve(spec.id, "Client letter 2026-12-01", t["user"])
    assert spec.client_approval == "approved" and spec.client_approval_ref == "Client letter 2026-12-01"
    with pytest.raises(HTTPException):
        await svc.client_approve(spec.id, "again", t["user"])
