# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""Labour budget control and bulk assignment edits (#594 phase 3/4).

Cost is hours times the assignment rate in the assignment's own currency; the
currency falls back to the project's. Currencies are never summed together, and
each total is rounded to that currency's minor unit (0, 2 or 3 decimals).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.core.currency_registry import money_quantum
from app.dependencies import (
    CurrentUserId,
    RequirePermission,
    SessionDep,
    accessible_project_ids,
    get_current_user_payload,
    verify_project_access,
)
from app.modules.resources.effort import estimate_at_completion, remaining_for_forecast, sum_or_none
from app.modules.resources.models import Assignment
from app.modules.resources.schemas import AssignmentResponse, AssignmentUpdate

ZERO = Decimal("0")
AT_RISK_FRACTION = Decimal("0.9")
_LIVE = ("proposed", "confirmed", "in_progress", "completed")

labour_router = APIRouter(tags=["resources"])
UserPayload = Annotated[dict[str, Any], Depends(get_current_user_payload)]


@dataclass(frozen=True)
class Line:
    project_id: uuid.UUID
    currency: str
    rate: Decimal
    planned_h: Decimal
    actual_h: Decimal
    # None: nobody estimated the hours left.
    etc_h: Decimal | None


def parse_budget(raw: Any) -> Decimal | None:
    """A labour budget stored as text on the project; blank or junk means none."""
    if raw is None or str(raw).strip() == "":
        return None
    try:
        value = Decimal(str(raw).strip())
    except InvalidOperation:
        return None
    return value if value.is_finite() and value >= 0 else None


def budget_status(eac: Decimal, budget: Decimal | None) -> str:
    if budget is None:
        return "no_budget"
    if eac > budget:
        return "over"
    if budget > 0 and eac >= budget * AT_RISK_FRACTION:
        return "at_risk"
    return "ok"


def forecast_status(eac: Decimal | None, known: Decimal, budget: Decimal | None) -> str:
    """Budget status; without a complete forecast only an overrun already certain is reported."""
    if eac is not None or budget is None or known > budget:
        return budget_status(known if eac is None else eac, budget)
    return "not_estimated"


def _money(value: Decimal, currency: str) -> Decimal:
    return value.quantize(money_quantum(currency or None), rounding=ROUND_HALF_UP)


def summarise(
    lines: list[Line], budgets: dict[uuid.UUID, Decimal | None], currencies: dict[uuid.UUID, str]
) -> list[dict]:
    """One row per project and currency. Only the project's own currency is compared with its budget."""
    groups: dict[tuple[uuid.UUID, str], list[Line]] = {}
    for ln in lines:
        groups.setdefault((ln.project_id, ln.currency or currencies.get(ln.project_id, "")), []).append(ln)
    rows: list[dict] = []
    for (pid, cur), items in sorted(groups.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])):
        planned = sum((i.planned_h * i.rate for i in items), ZERO)
        actual = sum((i.actual_h * i.rate for i in items), ZERO)
        etc = sum_or_none([None if i.etc_h is None else i.etc_h * i.rate for i in items])
        eac = estimate_at_completion(actual, etc)
        known = actual + sum((i.etc_h * i.rate for i in items if i.etc_h is not None), ZERO)
        own = cur == currencies.get(pid, "") or not currencies.get(pid, "")
        budget = budgets.get(pid) if own else None
        rows.append(
            {
                "project_id": pid,
                "currency": cur,
                "planned_h": sum((i.planned_h for i in items), ZERO),
                "actual_h": sum((i.actual_h for i in items), ZERO),
                "etc_h": sum_or_none([i.etc_h for i in items]),
                "not_estimated": sum(1 for i in items if i.etc_h is None),
                "planned_cost": _money(planned, cur),
                "actual_cost": _money(actual, cur),
                "etc_cost": None if etc is None else _money(etc, cur),
                "eac_cost": None if eac is None else _money(eac, cur),
                "budget": None if budget is None else _money(budget, cur),
                "variance": None if budget is None or eac is None else _money(budget - eac, cur),
                "status": forecast_status(eac, known, budget),
            }
        )
    return rows


class LabourBudgetRow(BaseModel):
    project_id: uuid.UUID
    project_name: str = ""
    currency: str
    planned_h: Decimal
    actual_h: Decimal
    # None, like etc_cost and eac_cost, while any booking has no estimate of the hours left.
    etc_h: Decimal | None
    # Bookings whose remaining hours are blank.
    not_estimated: int = 0
    planned_cost: Decimal
    actual_cost: Decimal
    etc_cost: Decimal | None
    eac_cost: Decimal | None
    budget: Decimal | None = None
    variance: Decimal | None = None
    status: str


class LabourBudgetResponse(BaseModel):
    rows: list[LabourBudgetRow]


async def labour_budget(
    session: Any, service: Any, allowed: set[uuid.UUID] | None, project_id: uuid.UUID | None
) -> dict:
    from app.modules.projects.models import Project

    stmt = select(Assignment).where(Assignment.status.in_(_LIVE), Assignment.project_id.is_not(None))
    if project_id is not None:
        stmt = stmt.where(Assignment.project_id == project_id)
    elif allowed is not None:
        stmt = stmt.where(Assignment.project_id.in_(allowed))
    rows = list((await session.execute(stmt)).scalars().all())
    pids = {a.project_id for a in rows}
    projects = {}
    if pids:
        projects = {p.id: p for p in (await session.execute(select(Project).where(Project.id.in_(pids)))).scalars()}
    lines: list[Line] = []
    actuals = await service.actual_hours_by_assignment(rows)
    for a in rows:
        planned = a.planned_effort_h or ZERO
        actual = actuals[a.id]["actual_h"]
        etc = remaining_for_forecast(a.status, a.remaining_effort_h)
        lines.append(Line(a.project_id, a.currency or "", a.cost_rate or ZERO, planned, actual, etc))
    budgets = {
        pid: parse_budget((getattr(p, "metadata_", None) or {}).get("labour_budget")) for pid, p in projects.items()
    }
    currencies = {pid: (p.currency or "") for pid, p in projects.items()}
    out = summarise(lines, budgets, currencies)
    for r in out:
        r["project_name"] = getattr(projects.get(r["project_id"]), "name", "") or ""
    return {"rows": out}


@labour_router.get("/portfolio/labour-budget", response_model=LabourBudgetResponse)
async def portfolio_labour_budget(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID | None = Query(default=None),
    _perm: None = Depends(RequirePermission("resources.read")),
) -> LabourBudgetResponse:
    """Labour cost per project: planned, actual, estimate to complete, EAC and the budget gap.

    The budget is the project's ``labour_budget`` metadata value; projects without
    one are reported as ``no_budget``. A project with a booking whose remaining hours
    are blank has no EAC and counts it under ``not_estimated``. Only projects the caller can reach are listed.
    """
    from app.modules.resources.service import ResourcesService

    if project_id is not None:
        await verify_project_access(project_id, user_id, session)
    allowed = await accessible_project_ids(session, user_id)
    data = await labour_budget(session, ResourcesService(session), allowed, project_id)
    return LabourBudgetResponse.model_validate(data)


# ── bulk edit ───────────────────────────────────────────────────────────


class BulkAssignmentEdit(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    priority: int | None = Field(default=None, ge=1, le=5)
    status: str | None = Field(default=None, pattern=r"^(confirmed|in_progress|completed|cancelled)$")
    shift_days: int | None = Field(default=None, ge=-3650, le=3650)


class BulkEditFailure(BaseModel):
    id: uuid.UUID
    code: str
    message: str = ""


class BulkEditResponse(BaseModel):
    updated: list[AssignmentResponse]
    failed: list[BulkEditFailure]


def _has(payload: dict[str, Any], permission: str) -> bool:
    from app.core.permissions import permission_registry

    role = payload.get("role", "")
    return (
        role == "admin"
        or permission in payload.get("permissions", [])
        or permission_registry.role_has_permission(role, permission)
    )


@labour_router.post("/assignments/bulk-update", response_model=BulkEditResponse)
async def bulk_update_assignments(
    body: BulkAssignmentEdit,
    user_id: CurrentUserId,
    session: SessionDep,
    payload: UserPayload,
    _perm: None = Depends(RequirePermission("resources.assign")),
) -> BulkEditResponse:
    """Set priority or status, or shift the window by whole days, on many assignments.

    Each row goes through the normal update path (conflict and status checks), so a
    row that cannot change is reported under ``failed`` and the rest still apply.
    """
    from app.modules.resources.service import ResourcesService

    if body.priority is None and body.status is None and body.shift_days is None:
        raise HTTPException(status_code=422, detail={"code": "nothing_to_change"})
    if body.status in ("confirmed", "in_progress") and not _has(payload, "resources.confirm_assignment"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "permission_denied", "permission": "resources.confirm_assignment"},
        )
    allowed = await accessible_project_ids(session, user_id)
    svc = ResourcesService(session)
    updated: list[Assignment] = []
    failed: list[BulkEditFailure] = []
    for aid in dict.fromkeys(body.ids):
        try:
            row = await svc.get_assignment(aid)
            if row.project_id is not None and allowed is not None and row.project_id not in allowed:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "assignment_not_found"})
            fields: dict[str, Any] = {}
            if body.priority is not None:
                fields["priority"] = body.priority
            if body.status is not None:
                fields["status"] = body.status
            if body.shift_days:
                delta = timedelta(days=body.shift_days)
                fields["start_at"] = row.start_at + delta
                fields["end_at"] = row.end_at + delta
            updated.append(await svc.update_assignment(aid, AssignmentUpdate(**fields)))
        except HTTPException as exc:
            detail = exc.detail.get("code", "") if isinstance(exc.detail, dict) else str(exc.detail)
            failed.append(BulkEditFailure(id=aid, code=str(exc.status_code), message=detail))
    return BulkEditResponse(updated=[AssignmentResponse.model_validate(a) for a in updated], failed=failed)
