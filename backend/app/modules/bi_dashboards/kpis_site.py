# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Site-control and CDE KPIs for the executive dashboards.

Registered into the same :data:`kpis.KPI_FORMULAS` registry as every other
system KPI (this module is imported at the bottom of :mod:`kpis`), so cards,
alerts, reports and snapshots reach them through ``kpis.compute``.

Each formula reads its source module lazily: a missing module yields a zero
reading, never an error at the dashboard. Breakdowns are plain JSON - a
mapping of group to number, or of group to ``{"ready", "total", "pct"}`` for
the readiness shares, which is what the ``breakdown_bar`` widget draws.
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from datetime import date as _date
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.bi_dashboards.kpi_spec import UNAVAILABLE_NO_DATA, UNAVAILABLE_ZERO_DENOMINATOR
from app.modules.bi_dashboards.kpi_spec_site import ASBUILT_EXCLUDED_STATUSES, ASBUILT_READY_STATUSES
from app.modules.bi_dashboards.kpis import (
    KPIComputation,
    _scope_portfolio,
    register_kpi,
    register_kpi_records,
)

logger = logging.getLogger(__name__)

UNSPECIFIED = "unspecified"
UNASSIGNED = "unassigned"
#: Default look-back for the CDE throughput readings when no period is given.
DEFAULT_WINDOW_WEEKS = 12
#: Portfolio approval lag reads at most this many projects' analytics.
MAX_ANALYTICS_PROJECTS = 25
HIDDEN_WORKS_ACCEPTED_RESULTS = ("pass", "conditional")
INSPECTION_EXCLUDED_STATUSES = ("void",)


def _scoped(stmt: Any, column: Any, project_id: uuid.UUID | None, allowed: set[uuid.UUID] | None) -> Any:
    if project_id is not None:
        stmt = stmt.where(column == project_id)
    return _scope_portfolio(stmt, column, project_id, allowed)


def _pct(part: int, whole: int) -> float:
    return round(part * 100.0 / whole, 2) if whole else 0.0


def _share_breakdown(rows: list[tuple[str, int, int]]) -> dict[str, dict[str, Any]]:
    """``(group, ready, total)`` rows folded into ``{group: {ready,total,pct}}``."""
    folded: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for group, ready, total in rows:
        folded[group][0] += int(ready or 0)
        folded[group][1] += int(total or 0)
    return {
        key: {"ready": r, "total": t, "pct": _pct(r, t)}
        for key, (r, t) in sorted(folded.items(), key=lambda kv: (-kv[1][1], kv[0]))
    }


def _share_reading(ready: int, total: int, breakdown: dict[str, Any]) -> KPIComputation:
    if not total:
        return KPIComputation(unit="percent", breakdown=breakdown, unavailable_reason=UNAVAILABLE_ZERO_DENOMINATOR)
    return KPIComputation(
        value=Decimal(str(_pct(ready, total))),
        unit="percent",
        source_record_count=total,
        breakdown=breakdown,
    )


def _zone_expr(model: Any) -> Any:
    """Zone of a site record: ``metadata.zone``, else ``metadata.level``, else its location text."""
    return func.coalesce(
        model.metadata_["zone"].as_string(),
        model.metadata_["level"].as_string(),
        model.location_description,
    )


def _window(period_start: _date | None, period_end: _date | None) -> tuple[datetime, datetime]:
    end = datetime.combine(period_end, datetime.max.time(), tzinfo=UTC) if period_end else datetime.now(UTC)
    start = (
        datetime.combine(period_start, datetime.min.time(), tzinfo=UTC)
        if period_start
        else end - timedelta(weeks=DEFAULT_WINDOW_WEEKS)
    )
    return start, end


def _iso_week(moment: datetime) -> str:
    year, week, _ = moment.isocalendar()
    return f"{year}-W{week:02d}"


# ── As-built and hidden-works readiness ─────────────────────────────────


@register_kpi(
    "asbuilt_readiness_pct",
    name="As-built readiness",
    unit="percent",
    category="site_control",
    source_modules=["oe_construction_control"],
    target_default=Decimal("100"),
    description="Share of live as-built records that are verified or recorded, by discipline and zone.",
)
async def asbuilt_readiness_pct(
    session: AsyncSession,
    project_id: uuid.UUID | None = None,
    allowed_project_ids: set[uuid.UUID] | None = None,
    **_: Any,
) -> KPIComputation:
    try:
        from app.modules.construction_control.models import AsBuiltRecord as R
    except ImportError:
        return KPIComputation(unit="percent")
    discipline = func.coalesce(R.discipline, UNSPECIFIED)
    zone = func.coalesce(_zone_expr(R), UNSPECIFIED)
    ready = func.sum(case((R.status.in_(ASBUILT_READY_STATUSES), 1), else_=0))
    stmt = (
        select(discipline, zone, ready, func.count(R.id))
        .where(R.status.notin_(ASBUILT_EXCLUDED_STATUSES))
        .group_by(discipline, zone)
    )
    rows = (await session.execute(_scoped(stmt, R.project_id, project_id, allowed_project_ids))).all()
    total_ready = sum(int(r[2] or 0) for r in rows)
    total = sum(int(r[3] or 0) for r in rows)
    breakdown = {
        "by_discipline": _share_breakdown([(r[0], r[2], r[3]) for r in rows]),
        "by_zone": _share_breakdown([(r[1], r[2], r[3]) for r in rows]),
    }
    return _share_reading(total_ready, total, breakdown)


@register_kpi(
    "hidden_works_readiness_pct",
    name="Hidden-works readiness",
    unit="percent",
    category="site_control",
    source_modules=["oe_construction_control"],
    target_default=Decimal("100"),
    description="Share of hidden-works inspections accepted (pass or conditional), by discipline and zone.",
)
async def hidden_works_readiness_pct(
    session: AsyncSession,
    project_id: uuid.UUID | None = None,
    allowed_project_ids: set[uuid.UUID] | None = None,
    **_: Any,
) -> KPIComputation:
    try:
        from app.modules.construction_control.models import Inspection as I  # noqa: E741
    except ImportError:
        return KPIComputation(unit="percent")
    # The inspection row has no discipline column; a discipline set on the
    # record's metadata is used when present.
    discipline = func.coalesce(I.metadata_["discipline"].as_string(), UNSPECIFIED)
    zone = func.coalesce(_zone_expr(I), UNSPECIFIED)
    ready = func.sum(case((I.result.in_(HIDDEN_WORKS_ACCEPTED_RESULTS), 1), else_=0))
    stmt = (
        select(discipline, zone, ready, func.count(I.id))
        .where(I.inspection_type == "hidden_works", I.status.notin_(INSPECTION_EXCLUDED_STATUSES))
        .group_by(discipline, zone)
    )
    rows = (await session.execute(_scoped(stmt, I.project_id, project_id, allowed_project_ids))).all()
    total_ready = sum(int(r[2] or 0) for r in rows)
    total = sum(int(r[3] or 0) for r in rows)
    breakdown = {
        "by_discipline": _share_breakdown([(r[0], r[2], r[3]) for r in rows]),
        "by_zone": _share_breakdown([(r[1], r[2], r[3]) for r in rows]),
    }
    return _share_reading(total_ready, total, breakdown)


@register_kpi(
    "hold_gates_blocking",
    name="Hold gates blocking work",
    unit="count",
    category="site_control",
    source_modules=["oe_construction_control"],
    target_default=Decimal("0"),
    description="Pending hold points that block progress until released, by point type and required party.",
)
async def hold_gates_blocking(
    session: AsyncSession,
    project_id: uuid.UUID | None = None,
    allowed_project_ids: set[uuid.UUID] | None = None,
    **_: Any,
) -> KPIComputation:
    try:
        from app.modules.construction_control.models import HoldGate as G
    except ImportError:
        return KPIComputation(unit="count")
    stmt = (
        select(G.point_type, G.required_party_role, func.count(G.id))
        .where(G.status == "pending", G.blocks_progress.is_(True))
        .group_by(G.point_type, G.required_party_role)
    )
    rows = (await session.execute(_scoped(stmt, G.project_id, project_id, allowed_project_ids))).all()
    by_type: Counter[str] = Counter()
    by_party: Counter[str] = Counter()
    for point_type, party, n in rows:
        by_type[point_type or UNSPECIFIED] += n
        by_party[party or UNSPECIFIED] += n
    total = sum(by_type.values())
    return KPIComputation(
        value=Decimal(total),
        unit="count",
        source_record_count=total,
        breakdown={"by_point_type": dict(by_type.most_common()), "by_required_party": dict(by_party.most_common())},
    )


@register_kpi_records("asbuilt_readiness_pct")
async def _asbuilt_not_ready_records(
    session: AsyncSession,
    project_id: uuid.UUID | None,
    limit: int,
    allowed_project_ids: set[uuid.UUID] | None = None,
) -> list[dict[str, Any]]:
    """The live as-built records that are not ready yet."""
    from app.modules.construction_control.models import AsBuiltRecord as R

    stmt = select(R).where(R.status.notin_(ASBUILT_EXCLUDED_STATUSES + ASBUILT_READY_STATUSES))
    stmt = _scoped(stmt, R.project_id, project_id, allowed_project_ids).order_by(R.created_at).limit(limit)
    return [
        {
            "kind": "asbuilt_record",
            "id": str(r.id),
            "ref": r.record_number,
            "description": (r.title or "")[:200],
            "status": r.status,
            "discipline": r.discipline or "",
            "project_id": str(r.project_id),
        }
        for r in (await session.execute(stmt)).scalars().all()
    ]


# ── Approvals: lag per stage and role, who holds them now ───────────────


def _days(hours: float | None) -> float:
    return round((hours or 0.0) / 24.0, 2)


@register_kpi(
    "approval_lag_days",
    name="Approval lag",
    unit="days",
    category="operational",
    source_modules=["oe_approval_routes"],
    description="Average days a decided approval step was held, by approver role and by route step.",
)
async def approval_lag_days(
    session: AsyncSession,
    project_id: uuid.UUID | None = None,
    allowed_project_ids: set[uuid.UUID] | None = None,
    **_: Any,
) -> KPIComputation:
    try:
        from app.modules.approval_routes.models import Route
        from app.modules.approval_routes.service import ApprovalRouteService
    except ImportError:
        return KPIComputation(unit="days")
    if project_id is not None:
        project_ids = [project_id]
    else:
        stmt = select(Route.project_id).where(Route.project_id.is_not(None)).distinct()
        stmt = _scope_portfolio(stmt, Route.project_id, None, allowed_project_ids)
        project_ids = list((await session.execute(stmt.limit(MAX_ANALYTICS_PROJECTS))).scalars().all())

    service = ApprovalRouteService(session)
    role_hours: dict[str, list[float]] = defaultdict(lambda: [0.0, 0])
    step_hours: dict[str, list[float]] = defaultdict(lambda: [0.0, 0])
    cycle_days: list[float] = []
    open_overdue = 0
    for pid in project_ids:
        analytics = await service.project_analytics(project_id=pid)
        open_overdue += analytics.kpis.open_overdue_now
        if analytics.kpis.avg_cycle_days is not None:
            cycle_days.append(analytics.kpis.avg_cycle_days)
        for stat in analytics.by_role:
            acc = role_hours[stat.role or UNSPECIFIED]
            acc[0] += stat.avg_hours * stat.decided_count
            acc[1] += stat.decided_count
        for stat in analytics.by_step:
            acc = step_hours[f"{stat.route_name} #{stat.ordinal}"]
            acc[0] += stat.avg_hours * stat.decided_count
            acc[1] += stat.decided_count

    decided = int(sum(n for _, n in role_hours.values()))
    if not decided:
        return KPIComputation(unit="days", unavailable_reason=UNAVAILABLE_NO_DATA)
    weighted = sum(h for h, _ in role_hours.values()) / decided
    return KPIComputation(
        value=Decimal(str(_days(weighted))),
        unit="days",
        source_record_count=decided,
        breakdown={
            "by_role": {k: _days(h / n) for k, (h, n) in role_hours.items() if n},
            "by_step": {k: _days(h / n) for k, (h, n) in step_hours.items() if n},
            "avg_cycle_days": round(sum(cycle_days) / len(cycle_days), 2) if cycle_days else None,
            "open_overdue_now": open_overdue,
        },
    )


@register_kpi(
    "approvals_held_now",
    name="Approvals waiting",
    unit="count",
    category="operational",
    source_modules=["oe_approval_routes"],
    target_default=Decimal("0"),
    description="Approval workflows waiting on a decision now, by who holds them (person, else role).",
)
async def approvals_held_now(
    session: AsyncSession,
    project_id: uuid.UUID | None = None,
    allowed_project_ids: set[uuid.UUID] | None = None,
    **_: Any,
) -> KPIComputation:
    try:
        from app.modules.approval_routes.models import Instance, Route, Step
        from app.modules.users.models import User
    except ImportError:
        return KPIComputation(unit="count")
    stmt = (
        select(Instance.id, Instance.current_assignee_user_id, Step.approver_role)
        .join(Route, Instance.route_id == Route.id)
        .outerjoin(Step, and_(Step.route_id == Instance.route_id, Step.ordinal == Instance.current_step_ordinal))
        .where(Instance.status == "pending")
    )
    rows = (await session.execute(_scoped(stmt, Route.project_id, project_id, allowed_project_ids))).all()
    if not rows:
        return KPIComputation(unit="count", breakdown={"by_holder": {}, "by_role": {}})
    user_ids = {r[1] for r in rows if r[1] is not None}
    names: dict[uuid.UUID, str] = {}
    if user_ids:
        user_rows = await session.execute(select(User.id, User.full_name, User.email).where(User.id.in_(user_ids)))
        names = {uid: (full or email) for uid, full, email in user_rows.all()}

    # A parallel step yields one row per approver role; count each instance once.
    holders: dict[uuid.UUID, tuple[str, str]] = {}
    for instance_id, assignee, role in rows:
        role_label = role or UNSPECIFIED
        holder = names.get(assignee) if assignee else None
        holders.setdefault(instance_id, (holder or role or UNASSIGNED, role_label))
    by_holder = Counter(h for h, _ in holders.values())
    by_role = Counter(r for _, r in holders.values())
    return KPIComputation(
        value=Decimal(len(holders)),
        unit="count",
        source_record_count=len(holders),
        breakdown={"by_holder": dict(by_holder.most_common()), "by_role": dict(by_role.most_common())},
    )


# ── Overdue issues by company ───────────────────────────────────────────


async def _companies_for(session: AsyncSession, owners: set[str]) -> dict[str, str]:
    """Owner value (contact id, user id) onto the company it belongs to."""
    ids: dict[str, uuid.UUID] = {}
    for raw in owners:
        try:
            ids[raw] = uuid.UUID(raw)
        except (ValueError, TypeError):
            continue
    if not ids:
        return {}
    from app.modules.contacts.models import Contact

    wanted = set(ids.values())
    stmt = select(Contact.id, Contact.user_id, Contact.company_name, Contact.legal_name).where(
        (Contact.id.in_(wanted)) | (Contact.user_id.in_(wanted))
    )
    by_uuid: dict[uuid.UUID, str] = {}
    for cid, user_id, company, legal in (await session.execute(stmt)).all():
        name = company or legal
        if not name:
            continue
        by_uuid.setdefault(cid, name)
        if user_id is not None:
            by_uuid.setdefault(user_id, name)
    return {raw: by_uuid[u] for raw, u in ids.items() if u in by_uuid}


@register_kpi(
    "overdue_issues_by_company",
    name="Overdue issues by company",
    unit="count",
    category="site_control",
    source_modules=["oe_deadlines", "oe_contacts"],
    target_default=Decimal("0"),
    description="Overdue items across the deadline register, grouped by the company of the party that owns them.",
)
async def overdue_issues_by_company(
    session: AsyncSession,
    project_id: uuid.UUID | None = None,
    allowed_project_ids: set[uuid.UUID] | None = None,
    **_: Any,
) -> KPIComputation:
    try:
        from app.modules.deadlines.service import compute_deadlines
    except ImportError:
        return KPIComputation(unit="count")
    if project_id is not None:
        project_ids: list[uuid.UUID] | None = [project_id]
    elif allowed_project_ids is not None:
        if not allowed_project_ids:
            return KPIComputation(unit="count")
        project_ids = list(allowed_project_ids)
    else:
        project_ids = None
    register = await compute_deadlines(session, project_ids, status="overdue", limit=5000)
    items = [it for it in register.items if it.classification == "overdue"]
    owners = {(it.owner_user_id or "").strip() for it in items} - {""}
    companies = await _companies_for(session, owners)

    by_company: Counter[str] = Counter()
    by_module: Counter[str] = Counter()
    for it in items:
        owner = (it.owner_user_id or "").strip()
        # A free-text owner is usually the party's name as typed, so it stands in.
        company = companies.get(owner) or (it.owner_name if owner and it.owner_name else None)
        by_company[company or UNASSIGNED] += 1
        by_module[it.module] += 1
    return KPIComputation(
        value=Decimal(len(items)),
        unit="count",
        source_record_count=len(items),
        breakdown={"by_company": dict(by_company.most_common()), "by_module": dict(by_module.most_common())},
    )


# ── CDE throughput ──────────────────────────────────────────────────────


@register_kpi(
    "cde_published_per_week",
    name="CDE revisions published per week",
    unit="count",
    category="cde",
    source_modules=["oe_cde"],
    description="Containers moved to the published state per week over the period (default: last 12 weeks).",
)
async def cde_published_per_week(
    session: AsyncSession,
    project_id: uuid.UUID | None = None,
    allowed_project_ids: set[uuid.UUID] | None = None,
    period_start: _date | None = None,
    period_end: _date | None = None,
    **_: Any,
) -> KPIComputation:
    try:
        from app.modules.cde.models import DocumentContainer as C
        from app.modules.cde.models import StateTransition as T
    except ImportError:
        return KPIComputation(unit="count")
    start, end = _window(period_start, period_end)
    stmt = (
        select(T.transitioned_at)
        .join(C, T.container_id == C.id)
        .where(T.to_state == "published", T.transitioned_at >= start, T.transitioned_at <= end)
    )
    moments = (await session.execute(_scoped(stmt, C.project_id, project_id, allowed_project_ids))).scalars().all()
    weeks = max(1, round((end - start).total_seconds() / (7 * 86400)))
    by_week = Counter(_iso_week(m if m.tzinfo else m.replace(tzinfo=UTC)) for m in moments)
    return KPIComputation(
        value=Decimal(str(round(len(moments) / weeks, 2))),
        unit="count",
        source_record_count=len(moments),
        breakdown={"by_week": dict(sorted(by_week.items())), "weeks": weeks, "published": len(moments)},
    )


@register_kpi(
    "cde_rejection_rate_pct",
    name="CDE review rejection rate",
    unit="percent",
    category="cde",
    source_modules=["oe_cde", "oe_approval_routes"],
    target_default=Decimal("10"),
    description="Share of decided reviews on the project's CDE review route that were rejected, over the period.",
)
async def cde_rejection_rate_pct(
    session: AsyncSession,
    project_id: uuid.UUID | None = None,
    allowed_project_ids: set[uuid.UUID] | None = None,
    period_start: _date | None = None,
    period_end: _date | None = None,
    **_: Any,
) -> KPIComputation:
    # The CDE state machine has no backward transition, so a rejection lives
    # in the review workflow the project chose in its CDE settings.
    try:
        from app.modules.approval_routes.models import Instance
        from app.modules.cde.models import CdeSettings as S
    except ImportError:
        return KPIComputation(unit="percent")
    start, end = _window(period_start, period_end)
    stmt = (
        select(Instance.status, func.count(Instance.id))
        .join(S, S.review_route_id == Instance.route_id)
        .where(
            Instance.status.in_(("approved", "rejected")),
            Instance.completed_at >= start,
            Instance.completed_at <= end,
        )
        .group_by(Instance.status)
    )
    counts = dict((await session.execute(_scoped(stmt, S.project_id, project_id, allowed_project_ids))).all())
    rejected = int(counts.get("rejected", 0))
    decided = rejected + int(counts.get("approved", 0))
    return _share_reading(rejected, decided, {"rejected": rejected, "decided": decided})


__all__ = [
    "approval_lag_days",
    "approvals_held_now",
    "asbuilt_readiness_pct",
    "cde_published_per_week",
    "cde_rejection_rate_pct",
    "hidden_works_readiness_pct",
    "hold_gates_blocking",
    "overdue_issues_by_company",
]
