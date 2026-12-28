# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Local charges API routes (mounted at /api/v1/local-charges).

GET    /charges/                    charges with their versions, paged, optional country and search
POST   /charges/                    enter a charge (its first version, unreviewed)
POST   /rules/{id}/versions         store a change as the next version
POST   /rules/{id}/review           mark a version as compared with its source
POST   /rules/{id}/withdraw         take a version out of use, with a reason
GET    /charge-names                names to offer for a country
POST   /calculate                   charges for a site and a day, nothing stored
POST   /validate                    run the local_charges rule set
GET    /calculations/?project_id=X  saved calculations of a project
POST   /calculations/               calculate and save in a project
DELETE /calculations/{id}           delete a saved calculation
"""

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query, status

from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.local_charges.schemas import (
    CalculateRequest,
    CalculationCreate,
    CalculationResponse,
    ChargeNames,
    ChargeResponse,
    Page,
    RuleContent,
    RuleCreate,
    RuleResponse,
    WithdrawRequest,
)
from app.modules.local_charges.service import LocalChargeService

router = APIRouter(tags=["local_charges"])
_READ = [Depends(RequirePermission("local_charges.read"))]
_WRITE = [Depends(RequirePermission("local_charges.write"))]
_REVIEW = [Depends(RequirePermission("local_charges.review"))]


def _service(session: SessionDep) -> LocalChargeService:
    return LocalChargeService(session)


@router.get("/charges/", response_model=Page[ChargeResponse], dependencies=_READ)
async def list_charges(
    country: str | None = Query(default=None, min_length=2, max_length=2),
    search: str | None = Query(default=None, max_length=200),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    today: date | None = Query(default=None, description="The user's date, which decides in force and expired."),
    service: LocalChargeService = Depends(_service),
) -> Page[ChargeResponse]:
    """List charges by place, each with its full history."""
    items, total = await service.list_charges(country, search, offset, limit, today)
    return Page(items=items, total=total, offset=offset, limit=limit)


@router.post("/charges/", response_model=RuleResponse, status_code=status.HTTP_201_CREATED, dependencies=_WRITE)
async def create_charge(
    data: RuleCreate, user_id: CurrentUserId, session: SessionDep, service: LocalChargeService = Depends(_service)
) -> RuleResponse:
    """Enter a charge. It stays provisional until someone reviews it."""
    row = await service.create_rule(data, user_id)
    await session.commit()
    return RuleResponse.model_validate(row)


@router.post(
    "/rules/{rule_id}/versions",
    response_model=RuleResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=_WRITE,
)
async def add_version(
    rule_id: uuid.UUID,
    data: RuleContent,
    user_id: CurrentUserId,
    session: SessionDep,
    service: LocalChargeService = Depends(_service),
) -> RuleResponse:
    """Store a change as a new version; the old one stays as it was."""
    row = await service.add_version(rule_id, data, user_id)
    await session.commit()
    return RuleResponse.model_validate(row)


@router.post("/rules/{rule_id}/review", response_model=RuleResponse, dependencies=_REVIEW)
async def review_rule(
    rule_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep, service: LocalChargeService = Depends(_service)
) -> RuleResponse:
    """Mark a version as compared with its source."""
    row = await service.review(rule_id, user_id)
    await session.commit()
    return RuleResponse.model_validate(row)


@router.post("/rules/{rule_id}/withdraw", response_model=RuleResponse, dependencies=_REVIEW)
async def withdraw_rule(
    rule_id: uuid.UUID,
    data: WithdrawRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: LocalChargeService = Depends(_service),
) -> RuleResponse:
    """Take a version out of use, with a reason."""
    row = await service.withdraw(rule_id, data.reason, user_id)
    await session.commit()
    return RuleResponse.model_validate(row)


@router.get("/charge-names", response_model=ChargeNames, dependencies=_READ)
async def charge_names(
    country: str = Query(min_length=2, max_length=2), service: LocalChargeService = Depends(_service)
) -> ChargeNames:
    """Names to offer for a country, so one charge is not entered under two spellings, and the bases in use."""
    return await service.charge_names(country)


@router.post("/calculate", response_model=None, dependencies=_READ)
async def calculate(data: CalculateRequest, service: LocalChargeService = Depends(_service)) -> dict:
    """Calculate the charges for a site and a day without storing anything."""
    return await service.calculate(data)


@router.post("/validate", response_model=None, dependencies=_READ)
async def validate(
    country: str | None = Query(default=None, min_length=2, max_length=2),
    service: LocalChargeService = Depends(_service),
) -> dict:
    """Run the local_charges rule set over the table."""
    return await service.validate(country)


@router.get("/calculations/", response_model=Page[CalculationResponse], dependencies=_READ)
async def list_calculations(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    service: LocalChargeService = Depends(_service),
) -> Page[CalculationResponse]:
    """Saved calculations of a project, newest first."""
    await verify_project_access(project_id, user_id, session)
    items, total = await service.list_calculations(project_id, offset, limit)
    return Page(items=items, total=total, offset=offset, limit=limit)


@router.post(
    "/calculations/",
    response_model=CalculationResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=_WRITE,
)
async def save_calculation(
    data: CalculationCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    service: LocalChargeService = Depends(_service),
) -> CalculationResponse:
    """Calculate again on the server and keep the result in the project."""
    await verify_project_access(data.project_id, user_id, session)
    row = await service.save_calculation(data, user_id)
    await session.commit()
    return CalculationResponse.model_validate(row)


@router.delete("/calculations/{calculation_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=_WRITE)
async def delete_calculation(
    calculation_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: LocalChargeService = Depends(_service),
) -> None:
    """Delete a saved calculation."""
    row = await service.get_calculation(calculation_id)
    await verify_project_access(row.project_id, user_id, session)
    await service.delete_calculation(row)
    await session.commit()
