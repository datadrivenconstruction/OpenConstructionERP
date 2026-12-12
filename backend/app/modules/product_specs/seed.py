# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Demo seed: four product specs that walk every status, including substitutions.

The figures are the worked examples of the module's domain spec. They are demo
fixture values, labelled as such in ``rate_source``; they are not market data.
Every step goes through :class:`ProductSpecService`, so compliance, approval
rules and history are exactly what a user would get. Products are proposed by
the catalogue import (no proposer) and approved by the project owner.

Idempotent: a project that already has any product spec is left alone.
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.models import BOQ, Position
from app.modules.product_specs.models import ProductSpec
from app.modules.product_specs.schemas import ApproveRequest, CandidateCreate, ProductSpecCreate, RequiredParam
from app.modules.product_specs.service import ProductSpecService
from app.modules.projects.models import Project
from app.modules.supplier_catalogs.models import CatalogItem

logger = logging.getLogger(__name__)

RATE_SOURCE = "Demo fixture values, not market data"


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
        # approve X, substitute Y after a manufacturer delay (+4.8 %, over the 3 % threshold), then order
        "script": [
            ("approve", 0, None),
            ("approve", 1, "Manufacturer of unit X announced a 14-week delay"),
            ("procure", None, None),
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


async def _positions(session: AsyncSession, project_id: uuid.UUID, count: int) -> list[Position]:
    stmt = (
        select(Position)
        .join(BOQ, BOQ.id == Position.boq_id)
        .where(BOQ.project_id == project_id, Position.quantity != "0", Position.quantity != "")
        .order_by(Position.ordinal)
        .limit(count)
    )
    return list((await session.execute(stmt)).scalars().all())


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
    positions = await _positions(session, project_id, len(DEMO_SPECS))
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
                position_ids=[positions[idx].id] if idx < len(positions) else [],
            ),
            approver,
        )
        for sku, name, rate, spec_json in demo["candidates"]:
            item = await _item(session, sku, name, spec_json)
            await svc.add_candidate(spec.id, CandidateCreate(catalog_item_id=item.id, unit_rate=rate), None)
        if approver:
            for action, cand_idx, reason in demo["script"]:
                cand = spec.candidates[cand_idx] if cand_idx is not None else None
                if action == "approve" and cand is not None:
                    is_swap = spec.status == "approved"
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
