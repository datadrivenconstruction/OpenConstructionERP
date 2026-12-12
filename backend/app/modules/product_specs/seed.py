# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Demo seed: four product specs that walk every status, including substitutions.

The figures are the worked examples of the module's domain spec. They are demo
fixture values, labelled as such in ``rate_source``; they are not market data.
Every step goes through :class:`ProductSpecService`, so compliance, approval
rules and history are exactly what a user would get. Products are proposed by
the catalogue import (no proposer) and approved by the project owner.

Each candidate carries the evidence its mandatory parameters ask for (one is
left out on purpose so the comparison shows a gap), the specs carry derived-item
rules (one unsourced, so it shows but is not priced), unconfirmed cost lands in
an allowance, and the AHU swap over the threshold waits for client approval.

Idempotent: a project that already has any product spec is left alone.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.models import BOQ, Position
from app.modules.product_specs.models import ProductSpec
from app.modules.product_specs.schemas import (
    ApproveRequest,
    CandidateCreate,
    DerivedRule,
    EvidenceCreate,
    ProductSpecCreate,
    RequiredParam,
)
from app.modules.product_specs.service import ProductSpecService, _today, exact_unit_factor
from app.modules.projects.models import Project
from app.modules.supplier_catalogs.models import CatalogItem

logger = logging.getLogger(__name__)

RATE_SOURCE = "Demo fixture values, not market data"
FACTOR_SOURCE = "Demo fixture factor, not a manufacturer value"


def _d(code: str, description: str, unit: str, basis: str, factor: str, source: str = FACTOR_SOURCE) -> DerivedRule:
    return DerivedRule(
        derived_code=code, description=description, unit=unit, basis=basis, factor=Decimal(factor), source=source
    )  # type: ignore[arg-type]


def _p(name: str, constraint: str, value: Any, unit: str = "", evidence: str = "") -> RequiredParam:
    return RequiredParam(name=name, constraint=constraint, value=value, unit=unit, evidence_type=evidence)  # type: ignore[arg-type]


# code, name, type, unit, benchmark, params, candidates (sku, name, rate, spec_json), script
DEMO_SPECS: tuple[dict[str, Any], ...] = (
    {
        "code": "W-01",
        "name": "Partition wall type W-01, metal stud, double board",
        "spec_type": "performance",
        "unit": "m2",
        "benchmark": Decimal("58.00"),
        "params": [
            _p("sound_reduction_rw", "min", 47, "dB", "test report"),
            _p("fire_resistance", "equals", "EI 90", "", "classification report"),
            _p("thickness", "max", 125, "mm"),
        ],
        "candidates": [
            (
                "DEMO-PS-W01-A",
                "Wall system A, 125 mm",
                Decimal("54.20"),
                {
                    "sound_reduction_rw": {"value": 52, "unit": "dB"},
                    "fire_resistance": "EI 90",
                    "thickness": {"value": 125, "unit": "mm"},
                },
            ),
            (
                "DEMO-PS-W01-B",
                "Wall system B, 100 mm",
                Decimal("51.90"),
                {
                    "sound_reduction_rw": {"value": 45, "unit": "dB"},
                    "fire_resistance": "EI 90",
                    "thickness": {"value": 100, "unit": "mm"},
                },
            ),
            (
                "DEMO-PS-W01-C",
                "Wall system C, 120 mm",
                Decimal("55.80"),
                {
                    "sound_reduction_rw": {"value": 50, "unit": "dB"},
                    "fire_resistance": "EI 90",
                    "thickness": {"value": 120, "unit": "mm"},
                },
            ),
        ],
        # approve A, reject B, then substitute C after approval
        "script": [
            ("approve", 0, None),
            ("reject", 1, "Rw 45 dB is below the required 47 dB"),
            ("approve", 2, "Supplier A cannot deliver before the dry-lining start"),
        ],
        "derived": [
            _d("SCREW-TN25", "Drywall screws, 2.6 per m2 per board side, two sides", "pcs", "per_m2", "5.2"),
            _d("TAPE-JOINT", "Joint tape", "m", "per_m2", "1.4"),
            _d("SEAL-ACOUSTIC", "Acoustic sealant at the wall head", "m", "per_m2", "0.35", source=""),
        ],
    },
    {
        "code": "WIN-03",
        "name": "Window WIN-03, 1.5 m2, proprietary or equal",
        "spec_type": "proprietary_or_equal",
        "unit": "pcs",
        "benchmark": Decimal("620.00"),
        "params": [
            _p("uw_value", "max", "1.4", "W/(m2K)", "data sheet"),
            _p("security_rating", "equals", "PAS 24", "", "certificate"),
        ],
        "candidates": [
            (
                "DEMO-PS-WIN03-A",
                "Window, named product",
                Decimal("620.00"),
                {"uw_value": {"value": "1.4", "unit": "W/(m2K)"}, "security_rating": "PAS 24"},
            ),
            (
                "DEMO-PS-WIN03-B",
                "Window, contractor alternative",
                Decimal("575.00"),
                {"uw_value": {"value": "1.3", "unit": "W/(m2K)"}},
            ),
        ],
        "script": [],  # still comparing: B has not stated its security rating yet
        "no_evidence": {"DEMO-PS-WIN03-B": ["certificate"]},
        "derived": [
            _d("SEAL-PERIM", "Perimeter sealant, 4.9 m per window", "m", "per_perimeter", "4.9"),
            _d("FIX-WIN", "Frame fixings", "pcs", "per_piece", "8"),
        ],
    },
    {
        "code": "AHU-01",
        "name": "Air handling unit AHU-01",
        "spec_type": "performance",
        "unit": "pcs",
        "benchmark": Decimal("148000.00"),
        "params": [
            _p("airflow", "min", 4720, "L/s", "data sheet"),
            _p("cooling_capacity", "min", 105, "kW", "data sheet"),
            _p("external_static_pressure", "min", 500, "Pa"),
            _p("sound_power", "max", 78, "dB(A)", "test report"),
        ],
        "candidates": [
            (
                "DEMO-PS-AHU01-X",
                "AHU unit X",
                Decimal("139500.00"),
                {
                    "airflow": {"value": 4800, "unit": "L/s"},
                    "cooling_capacity": {"value": 108, "unit": "kW"},
                    "external_static_pressure": {"value": 520, "unit": "Pa"},
                    "sound_power": {"value": 76, "unit": "dB(A)"},
                },
            ),
            (
                "DEMO-PS-AHU01-Y",
                "AHU unit Y",
                Decimal("146200.00"),
                {
                    "airflow": {"value": 4750, "unit": "L/s"},
                    "cooling_capacity": {"value": 106, "unit": "kW"},
                    "external_static_pressure": {"value": 500, "unit": "Pa"},
                    "sound_power": {"value": 77, "unit": "dB(A)"},
                },
            ),
        ],
        # approve and order X, then substitute Y after a manufacturer delay (+4.8 %, over the 3 % threshold)
        "script": [
            ("approve", 0, None),
            ("procure", None, None),
            ("approve", 1, "Manufacturer of unit X announced a 14-week delay"),
        ],
        "derived": [
            _d("ISO-VIB", "Vibration isolators", "pcs", "per_piece", "4"),
            _d("LAB-CTRL", "Controls commissioning labour", "h", "per_unit", "18"),
        ],
    },
    {
        "code": "FL-01",
        "name": "Floor finish FL-01, wet areas",
        "spec_type": "performance",
        "unit": "m2",
        "benchmark": Decimal("42.00"),
        "params": [_p("slip_resistance", "in", ["R10", "R11"], "", "test report")],
        "candidates": [],
        "script": [],
    },
)


async def _item(session: AsyncSession, sku: str, name: str, spec_json: dict[str, Any]) -> CatalogItem:
    item = (await session.execute(select(CatalogItem).where(CatalogItem.sku == sku))).scalar_one_or_none()
    if item is None:
        item = CatalogItem(sku=sku, name=name, spec_json=spec_json, unit_of_measure="pcs")
        session.add(item)
        await session.flush()
    return item


async def _positions(session: AsyncSession, project_id: uuid.UUID, units: list[str]) -> list[Position | None]:
    """One unused position per demo spec, measured in a unit that converts exactly to the spec's."""
    stmt = (
        select(Position)
        .join(BOQ, BOQ.id == Position.boq_id)
        .where(BOQ.project_id == project_id, Position.quantity != "0", Position.quantity != "")
        .order_by(Position.ordinal)
        .limit(2000)
    )
    pool = list((await session.execute(stmt)).scalars().all())
    picked: list[Position | None] = []
    for unit in units:
        match = next((p for p in pool if exact_unit_factor(p.unit, unit) is not None), None)
        if match is not None:
            pool.remove(match)
        picked.append(match)
    return picked


async def _evidence(
    svc: ProductSpecService, spec: ProductSpec, candidate_id: uuid.UUID, sku: str, skip: list[str]
) -> None:
    """One document per mandatory evidence type, valid for two years from today."""
    kinds = {str(p.get("evidence_type") or "").lower() for p in spec.required_params if p.get("mandatory", True)}
    for kind in sorted(k for k in kinds if k and k not in skip):
        await svc.add_evidence(
            spec.id,
            candidate_id,
            EvidenceCreate(
                evidence_type=kind,
                ref=f"{sku}-{kind.replace(' ', '-').upper()}",
                issuer="Demo test institute (fixture)",
                valid_until=_today() + timedelta(days=730),
            ),
            None,
        )


async def seed_product_specs_demo(session: AsyncSession, project_id: uuid.UUID) -> int:
    """Seed the demo specs into one project; return the number of specs written."""
    existing = await session.scalar(
        select(func.count()).select_from(ProductSpec).where(ProductSpec.project_id == project_id)
    )
    if existing:
        return 0
    project = await session.get(Project, project_id)
    if project is None:
        return 0
    approver = str(project.owner_id) if project.owner_id else None
    currency = (project.currency or "EUR").upper()
    positions = await _positions(session, project_id, [str(d["unit"]) for d in DEMO_SPECS])
    svc = ProductSpecService(session)
    written = 0
    for idx, demo in enumerate(DEMO_SPECS):
        spec = await svc.create_spec(
            ProductSpecCreate(
                project_id=project_id,
                code=demo["code"],
                name=demo["name"],
                spec_type=demo["spec_type"],
                unit=demo["unit"],
                required_params=demo["params"],
                benchmark_unit_rate=demo["benchmark"],
                currency=currency,
                rate_source=RATE_SOURCE,
                position_ids=[positions[idx].id] if positions[idx] is not None else [],
                derived_rules=demo.get("derived", []),
            ),
            approver,
        )
        for sku, name, rate, spec_json in demo["candidates"]:
            item = await _item(session, sku, name, spec_json)
            await svc.add_candidate(spec.id, CandidateCreate(catalog_item_id=item.id, unit_rate=rate), None)
            await _evidence(svc, spec, spec.candidates[-1].id, sku, demo.get("no_evidence", {}).get(sku, []))
        if approver:
            for action, cand_idx, reason in demo["script"]:
                cand = spec.candidates[cand_idx] if cand_idx is not None else None
                if action == "approve" and cand is not None:
                    is_swap = spec.status in ("approved", "procured")
                    await svc.approve(
                        spec.id,
                        ApproveRequest(candidate_id=cand.id, change_reason=reason if is_swap else None),
                        approver,
                    )
                elif action == "reject" and cand is not None:
                    await svc.reject_candidate(spec.id, cand.id, reason or "", approver)
                elif action == "procure":
                    await svc.mark_procured(spec.id, approver)
        written += 1
    logger.info("product specs demo seed: %d specs for %s", written, project_id)
    return written
