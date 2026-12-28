# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Routes of the payment breakdown (schedule of values mapped to the BOQ).

    GET  /contracts/{id}/sov/breakdown          - the mapping, reconciled
    GET  /contracts/{id}/sov/breakdown/export   - the mapping as a CSV table, also the import template
    GET  /contracts/{id}/sov/breakdown/plan     - planned billing by month from the schedule
    POST /contracts/{id}/sov/breakdown/suggest  - draft shares by code, section or classification
    POST /contracts/{id}/sov/breakdown/read     - draft shares from an uploaded table
    POST /contracts/{id}/sov/breakdown/preview  - what a mapping would change
    POST /contracts/{id}/sov/breakdown/apply    - write a previewed mapping

Only ``apply`` writes. Money travels as strings.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.core.content_disposition import attachment_disposition
from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.contracts import sov_breakdown_service as breakdown
from app.modules.contracts.schemas import FiniteDecimal
from app.modules.contracts.service import ContractsService
from app.modules.contracts.sov_spend_plan import as_payload, contract_spend_plan

breakdown_router = APIRouter()

_READ = Depends(RequirePermission("contracts.read"))
_WRITE = Depends(RequirePermission("contracts.update"))
MAX_FILE_BYTES = 10 * 1024 * 1024


class BreakdownShare(BaseModel):
    """One position on one payment line. ``line`` is a line id or the key of a new line."""

    line: str = Field(min_length=1, max_length=100)
    boq_position_id: uuid.UUID
    basis: Literal["percent", "amount", "rest"] = "rest"
    value: FiniteDecimal | None = None


class BreakdownNewLine(BaseModel):
    key: str = Field(pattern=r"^new:", max_length=100)
    code: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=5000)
    scope_section: str = Field(default="", max_length=255)
    value: FiniteDecimal | None = None


class BreakdownPayload(BaseModel):
    """The whole mapping the contract should have."""

    rows: list[BreakdownShare] = Field(default_factory=list, max_length=20000)
    new_lines: list[BreakdownNewLine] = Field(default_factory=list, max_length=2000)
    manual_lines: list[str] = Field(default_factory=list, max_length=20000)
    new_line_values: Literal["mapped", "contract_sum"] = "mapped"
    boq_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    # ``mapping_hash`` of the breakdown the editor opened; apply cannot do without it.
    mapping_hash: str = Field(default="", max_length=64)


class BreakdownApply(BreakdownPayload):
    fingerprint: str = Field(min_length=64, max_length=64)
    mapping_hash: str = Field(min_length=64, max_length=64)


class BreakdownSuggest(BaseModel):
    boq_id: uuid.UUID
    group_by: Literal["existing", "position", "section", "classification"] = "existing"


async def _contract(session: Any, contract_id: uuid.UUID, user_id: str) -> Any:
    contract = await ContractsService(session).get_contract(contract_id)
    await verify_project_access(contract.project_id, str(user_id), session)
    return contract


@breakdown_router.get("/contracts/{contract_id}/sov/breakdown", dependencies=[_READ])
async def get_breakdown(
    contract_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    boq_id: uuid.UUID | None = Query(default=None, description="Also list the positions of this bill"),
    positions: bool = Query(default=True),
) -> dict[str, Any]:
    """Which BOQ positions each payment line covers, and whether everything adds up."""
    contract = await _contract(session, contract_id, user_id)
    state = await breakdown.load_state(session, contract, [boq_id] if boq_id else [])
    return await breakdown.view(breakdown.current_plan(state), with_positions=positions)


@breakdown_router.get("/contracts/{contract_id}/sov/breakdown/export", dependencies=[_READ])
async def export_breakdown(contract_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> Response:
    """The mapping as a CSV table that the import reads back."""
    contract = await _contract(session, contract_id, user_id)
    text = breakdown.export_csv(await breakdown.load_state(session, contract))
    name = f"{contract.code or 'contract'}_payment_breakdown.csv"
    return Response(
        content=text.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": attachment_disposition(name)},
    )


@breakdown_router.get("/contracts/{contract_id}/sov/breakdown/plan", dependencies=[_READ])
async def get_spend_plan(contract_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> dict[str, Any]:
    """Contract value to be earned per month, from the schedule dates of the mapped positions."""
    contract = await _contract(session, contract_id, user_id)
    return as_payload(await contract_spend_plan(session, contract), contract.currency or "")


@breakdown_router.post("/contracts/{contract_id}/sov/breakdown/suggest", dependencies=[_READ])
async def suggest_breakdown(
    contract_id: uuid.UUID, body: BreakdownSuggest, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    """Draft shares for the positions of a bill no line covers yet. Nothing is stored."""
    contract = await _contract(session, contract_id, user_id)
    return await breakdown.suggest(session, contract, body.boq_id, body.group_by)


@breakdown_router.post("/contracts/{contract_id}/sov/breakdown/read", dependencies=[_READ])
async def read_breakdown_file(
    contract_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    file: UploadFile = File(...),
    boq_id: uuid.UUID | None = Form(default=None),
) -> dict[str, Any]:
    """Draft shares from an xlsx or csv table. Nothing is stored; unplaced rows are listed."""
    contract = await _contract(session, contract_id, user_id)
    content = await file.read(MAX_FILE_BYTES + 1)
    if len(content) > MAX_FILE_BYTES:
        raise breakdown.unreadable_file(status.HTTP_413_CONTENT_TOO_LARGE)
    return await breakdown.read_file(session, contract, boq_id, content, file.filename or "")


@breakdown_router.post("/contracts/{contract_id}/sov/breakdown/preview", dependencies=[_READ])
async def preview_breakdown(
    contract_id: uuid.UUID, body: BreakdownPayload, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    """What the mapping would look like and what stands against it. Nothing is stored."""
    contract = await _contract(session, contract_id, user_id)
    state = await breakdown.state_for(session, contract, body)
    return await breakdown.view(breakdown.build_plan(state, body), with_positions=False)


@breakdown_router.post("/contracts/{contract_id}/sov/breakdown/apply", dependencies=[_WRITE])
async def apply_breakdown(
    contract_id: uuid.UUID, body: BreakdownApply, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    """Write a mapping exactly as its preview showed it."""
    await _contract(session, contract_id, user_id)
    return await breakdown.apply(session, contract_id, body, body.fingerprint, actor_id=str(user_id))
