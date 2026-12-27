# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Puerto Rico regional pack API routes.

Endpoints:
    GET  /config/                    - the pack configuration
    GET  /municipalities/            - municipalities with a rule directory entry
    POST /municipal-charges/         - arbitrio, patente and IVU from the local_charges rules, flagged when unverified
    POST /rates/validate/            - validate and normalise dated local rate rows
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.dependencies import RequirePermission, SessionDep, get_current_user_id
from app.modules.local_charges.service import LocalChargeService
from app.modules.us_pr_pack import municipal, rates
from app.modules.us_pr_pack.config import PACK_CONFIG

router = APIRouter(dependencies=[Depends(get_current_user_id)])


class ChargeOverride(BaseModel):
    rate_pct: Decimal = Field(ge=0, le=100)
    reviewed_by: str
    source_ordinance: str


class ChargeRequest(BaseModel):
    municipality: str
    on: date
    construction_cost: Decimal = Field(default=Decimal(0), ge=0)
    gross_receipts: Decimal = Field(default=Decimal(0), ge=0)
    taxable_sales: Decimal = Field(default=Decimal(0), ge=0)
    exemptions: list[str] = Field(default_factory=list)
    overrides: dict[str, ChargeOverride] = Field(default_factory=dict)


class RateRows(BaseModel):
    rows: list[dict[str, Any]] = Field(max_length=5000)


@router.get("/config/")
async def get_config() -> dict:
    return PACK_CONFIG


@router.get("/municipalities/")
async def list_municipalities() -> dict:
    return {"municipalities": municipal.municipalities()}


@router.post("/municipal-charges/", dependencies=[Depends(RequirePermission("local_charges.read"))])
async def municipal_charges(body: ChargeRequest, session: SessionDep) -> dict:
    rules = await LocalChargeService(session).charge_rules(municipal.COUNTRY)
    try:
        return municipal.calculate_all(
            body.municipality,
            {
                "construction_cost": body.construction_cost,
                "gross_receipts": body.gross_receipts,
                "taxable_sales": body.taxable_sales,
            },
            body.on,
            rules=rules,
            exemptions=body.exemptions,
            overrides={k: v.model_dump(mode="json") for k, v in body.overrides.items()},
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc


@router.post("/rates/validate/")
async def validate_rates(body: RateRows) -> dict:
    accepted, rejected = rates.normalize_rows(body.rows)
    return {"accepted": accepted, "rejected": rejected}
