# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Solicitations API, mounted at /api/v1/solicitations.

Company-level: solicitations, surety programs and bid bonds exist before any project, so access is by
permission, not by project membership.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query

from app.dependencies import CurrentUserId, RequirePermission, SessionDep
from app.modules.solicitations.schemas import (
    BondCreate,
    BondOut,
    BondUpdate,
    ConfirmRelease,
    ExtendBond,
    LinkAward,
    Page,
    ProgramCreate,
    ProgramOut,
    ProgramUpdate,
    SolicitationCreate,
    SolicitationOut,
    SolicitationUpdate,
    paginate,
)
from app.modules.solicitations.service import SolicitationsService

router = APIRouter(tags=["solicitations"])

_READ = Depends(RequirePermission("solicitations.read"))
_CREATE = Depends(RequirePermission("solicitations.create"))
_UPDATE = Depends(RequirePermission("solicitations.update"))


def _svc(session: SessionDep) -> SolicitationsService:
    return SolicitationsService(session)


Svc = Depends(_svc)


@router.get("/capacity/", dependencies=[_READ])
async def capacity(
    as_of: date | None = None,
    stale_after_days: int = Query(default=90, ge=1, le=3650),
    svc: SolicitationsService = Svc,
) -> dict[str, Any]:
    return await svc.capacity(as_of, stale_after_days)


@router.get("/surety-programs/", response_model=Page[ProgramOut], dependencies=[_READ])
async def list_programs(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=1000),
    svc: SolicitationsService = Svc,
):
    return paginate(await svc.list_programs(), offset, limit)


@router.post("/surety-programs/", response_model=ProgramOut, status_code=201, dependencies=[_CREATE])
async def create_program(data: ProgramCreate, svc: SolicitationsService = Svc):
    return await svc.create_program(data)


@router.patch("/surety-programs/{program_id}/", response_model=ProgramOut, dependencies=[_UPDATE])
async def update_program(program_id: uuid.UUID, data: ProgramUpdate, svc: SolicitationsService = Svc):
    return await svc.update_program(program_id, data)


@router.get("/bonds/", response_model=Page[BondOut], dependencies=[_READ])
async def list_bonds(
    solicitation_id: uuid.UUID | None = None,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=1000),
    svc: SolicitationsService = Svc,
):
    rows = [await svc.bond_out(b) for b in await svc.list_bonds(solicitation_id)]
    return paginate(rows, offset, limit)


@router.post("/bonds/", response_model=BondOut, status_code=201, dependencies=[_CREATE])
async def create_bond(data: BondCreate, user_id: CurrentUserId, svc: SolicitationsService = Svc):
    return await svc.bond_out(await svc.create_bond(data, user_id))


@router.get("/bonds/{bond_id}/", response_model=BondOut, dependencies=[_READ])
async def get_bond(bond_id: uuid.UUID, svc: SolicitationsService = Svc):
    return await svc.bond_out(await svc.get_bond(bond_id))


@router.patch("/bonds/{bond_id}/", response_model=BondOut, dependencies=[_UPDATE])
async def update_bond(bond_id: uuid.UUID, data: BondUpdate, svc: SolicitationsService = Svc):
    return await svc.bond_out(await svc.update_bond(bond_id, data))


@router.post("/bonds/{bond_id}/extend/", response_model=BondOut, dependencies=[_UPDATE])
async def extend_bond(bond_id: uuid.UUID, data: ExtendBond, svc: SolicitationsService = Svc):
    return await svc.bond_out(await svc.extend_bond(bond_id, data))


@router.post("/bonds/{bond_id}/request-release/", response_model=BondOut, dependencies=[_UPDATE])
async def request_release(bond_id: uuid.UUID, svc: SolicitationsService = Svc):
    return await svc.bond_out(await svc.request_release(bond_id))


@router.post("/bonds/{bond_id}/confirm-release/", response_model=BondOut, dependencies=[_UPDATE])
async def confirm_release(bond_id: uuid.UUID, data: ConfirmRelease, svc: SolicitationsService = Svc):
    return await svc.bond_out(await svc.confirm_release(bond_id, data.on))


@router.post("/bonds/{bond_id}/link-award/", response_model=BondOut, dependencies=[_UPDATE])
async def link_award(bond_id: uuid.UUID, data: LinkAward, svc: SolicitationsService = Svc):
    return await svc.bond_out(await svc.link_award(bond_id, data.guarantee_ids))


@router.get("/bonds/{bond_id}/estimating-cost/", dependencies=[_READ])
async def estimating_cost(bond_id: uuid.UUID, svc: SolicitationsService = Svc) -> dict[str, Any]:
    return await svc.estimating_cost(bond_id)


@router.get("/", response_model=Page[SolicitationOut], dependencies=[_READ])
async def list_solicitations(
    status: str | None = Query(default=None, max_length=20),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=1000),
    svc: SolicitationsService = Svc,
):
    return paginate(await svc.list_solicitations(status), offset, limit)


@router.post("/", response_model=SolicitationOut, status_code=201, dependencies=[_CREATE])
async def create_solicitation(data: SolicitationCreate, user_id: CurrentUserId, svc: SolicitationsService = Svc):
    return await svc.create_solicitation(data, user_id)


@router.get("/{solicitation_id}/", response_model=SolicitationOut, dependencies=[_READ])
async def get_solicitation(solicitation_id: uuid.UUID, svc: SolicitationsService = Svc):
    return await svc.get_solicitation(solicitation_id)


@router.patch("/{solicitation_id}/", response_model=SolicitationOut, dependencies=[_UPDATE])
async def update_solicitation(solicitation_id: uuid.UUID, data: SolicitationUpdate, svc: SolicitationsService = Svc):
    return await svc.update_solicitation(solicitation_id, data)
