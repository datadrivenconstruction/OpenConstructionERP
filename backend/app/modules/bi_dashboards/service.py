# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Service layer for the BI Dashboards module.

All cross-module reads route through :mod:`.kpis` so the service itself
never imports another module's models directly. This keeps the
read-only contract enforceable.
"""

from __future__ import annotations

import asyncio
import calendar
import logging
import uuid
from datetime import UTC, datetime, time, timedelta
from datetime import date as _date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import event_bus
from app.modules.bi_dashboards import kpi_spec as _kpi_spec
from app.modules.bi_dashboards import kpis as _kpis
from app.modules.bi_dashboards import snapshot as _snapshot
from app.modules.bi_dashboards.alert_dsl import (
    evaluate_alert_expression,
    validate_alert_expression,
)
from app.modules.bi_dashboards.models import (
    AlertRule,
    BenchmarkSet,
    Dashboard,
    DashboardWidget,
    KPIValue,
    ReportDefinition,
    ReportRun,
    ReportSchedule,
    SavedFilter,
)
from app.modules.bi_dashboards.report_builder import (
    build_report,
    export_widget_csv,
    export_widget_svg,
)
from app.modules.bi_dashboards.repository import BIDashboardsRepository
from app.modules.bi_dashboards.schemas import (
    AlertRuleCreate,
    BenchmarkSetCreate,
    BenchmarkSetUpdate,
    DashboardCreate,
    DashboardEvaluateResponse,
    DashboardRenderResponse,
    DashboardUpdate,
    KPIComputeResponse,
    KPIDefinitionCreate,
    KPIHistoryPoint,
    ReportDefinitionCreate,
    ReportDefinitionUpdate,
    ReportRunResponse,
    ReportScheduleCreate,
    ReportScheduleUpdate,
    SavedFilterCreate,
    WidgetCreate,
    WidgetEvaluateResult,
    WidgetRead,
    WidgetRenderResult,
    WidgetUpdate,
)
from app.modules.bi_dashboards.widget_registry import validate_widget

logger = logging.getLogger(__name__)

#: What a custom KPI's ``formula_ref`` says. It names no Python function
#: on purpose - the behaviour lives in ``spec_json``, and a lookup of this
#: string in ``KPI_FORMULAS`` is meant to miss so the spec path runs.
_CUSTOM_FORMULA_REF = "spec"


class CustomKPICodeInUse(Exception):
    """The requested KPI code is already taken."""

    def __init__(self, code: str, reason: str) -> None:
        self.code = code
        self.reason = reason
        super().__init__(f"KPI code '{code}' is not available: {reason}.")


class CustomKPINotFound(Exception):
    """No KPI definition row carries the requested code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(f"No KPI definition with code '{code}'.")


class CustomKPIIsSystem(Exception):
    """A built-in KPI cannot be deleted - it would come back on next boot."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(f"KPI '{code}' is a built-in definition and cannot be deleted.")


class EstimateNotFound(Exception):
    """The requested estimate does not exist."""

    def __init__(self, boq_id: uuid.UUID) -> None:
        self.boq_id = boq_id
        super().__init__(f"No estimate with id '{boq_id}'.")


class KPIScopeUnavailable(Exception):
    """The reading that was asked for is not the reading this KPI gives.

    Two directions, one failure: an estimate asked of a KPI that has no
    estimate of its own, and a project-wide number asked of a KPI that is
    defined per estimate. Raised instead of quietly answering with the
    other scope, because both figures are always reachable and are
    plausible numbers of the right order of magnitude. That is what makes
    returning one under the other's label the worst available failure -
    nothing in the reading says it is not the answer that was asked for.
    """

    def __init__(self, code: str, reason: str, *, asked_for: str = "a single estimate") -> None:
        self.code = code
        self.reason = reason
        self.asked_for = asked_for
        super().__init__(f"KPI '{code}' cannot be computed for {asked_for}: {reason}.")


#: How each referrer kind is named in a refusal, in the order they are
#: listed. Adding a kind to
#: :meth:`~app.modules.bi_dashboards.repository.BIDashboardsRepository.list_kpi_code_referrers`
#: without adding it here would leave the refusal counting it as nothing.
_REFERRER_LABELS: tuple[tuple[str, str], ...] = (
    ("widgets", "widget(s)"),
    ("alerts", "alert rule(s)"),
    ("reports", "report definition(s)"),
)


class CustomKPIInUse(Exception):
    """Something still points at the KPI, so deleting it would blind them."""

    def __init__(self, code: str, referrers: dict[str, list[uuid.UUID]]) -> None:
        self.code = code
        self.referrers = referrers
        # Only the kinds that actually hold something are named. A message
        # that reports "0 widget(s)" next to the real referrer reads as a
        # contradiction of itself, which is the kind of quietly wrong text
        # this guard is here to avoid producing.
        counted = [f"{len(referrers.get(key) or [])} {label}" for key, label in _REFERRER_LABELS if referrers.get(key)]
        listed = ", ".join(counted) if counted else "something that could not be named"
        super().__init__(
            f"KPI '{code}' is still referenced by {listed}. Repoint or remove them first.",
        )


def _widget_estimate_id(widget: Any) -> uuid.UUID | None:
    """The estimate a widget is pinned to, or ``None`` for the project.

    Mirrors how a widget has always pinned its project: a key in
    ``config_json``, read defensively because that column is user-editable
    JSON and an unparseable id there must render the project figure rather
    than raise on a dashboard.
    """
    config = widget.config_json
    if not isinstance(config, dict):
        return None
    raw = config.get("boq_id")
    if not raw:
        return None
    if isinstance(raw, uuid.UUID):
        return raw
    try:
        return uuid.UUID(str(raw))
    except Exception:
        return None


def _config_project(widget: Any, allowed_project_ids: set[uuid.UUID] | None) -> uuid.UUID | None:
    """The project a widget's config names, only when the caller may read it."""
    cfg = widget.config_json if isinstance(widget.config_json, dict) else {}
    raw = cfg.get("project_id")
    if not raw:
        return None
    try:
        pid = raw if isinstance(raw, uuid.UUID) else uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None
    if allowed_project_ids is not None and pid not in allowed_project_ids:
        return None
    return pid


def _pinned_project(dashboard: Any, allowed_project_ids: set[uuid.UUID] | None) -> uuid.UUID | None:
    """The project a project-scoped dashboard reads, when the caller may read it.

    Without it a project dashboard showed the portfolio figure on every card.
    Outside the caller's scope it stays ``None``, so the reading falls back to
    the portfolio narrowed to that scope rather than leaking a project.
    """
    pid = getattr(dashboard, "project_id", None)
    if pid is None or (allowed_project_ids is not None and pid not in allowed_project_ids):
        return None
    return pid


def _safe_publish(name: str, data: dict[str, Any]) -> None:
    """Fire-and-forget event publish that never crashes the caller."""
    try:
        event_bus.publish_detached(name, data, source_module="oe_bi_dashboards")
    except Exception:
        logger.debug("bi_dashboards: event publish failed: %s", name)


def _now() -> datetime:
    return datetime.now(UTC)


# ── Scheduling helpers ─────────────────────────────────────────────────


def compute_next_run_at(
    *,
    frequency: str,
    time_of_day: str,
    day_of_week: int | None,
    day_of_month: int | None,
    base: datetime | None = None,
) -> datetime:
    """Return the next UTC datetime a schedule should fire.

    Pure function - testable without a DB. ``time_of_day`` is ``HH:MM``
    in UTC for simplicity (real impl would honour ``timezone``).
    """
    now = base or _now()
    try:
        hh, mm = (int(p) for p in time_of_day.split(":"))
    except Exception:
        hh, mm = 8, 0
    target_time = time(hour=hh, minute=mm, tzinfo=UTC)

    candidate = datetime.combine(now.date(), target_time)
    if frequency == "daily":
        if candidate <= now:
            candidate = candidate + timedelta(days=1)
        return candidate

    if frequency == "weekly":
        dow = day_of_week if day_of_week is not None else 0
        delta_days = (dow - now.weekday()) % 7
        candidate = datetime.combine(
            now.date() + timedelta(days=delta_days),
            target_time,
        )
        if candidate <= now:
            candidate = candidate + timedelta(days=7)
        return candidate

    if frequency == "monthly":
        dom = day_of_month if day_of_month is not None else 1
        year, month = now.year, now.month
        last_day = calendar.monthrange(year, month)[1]
        target_day = min(dom, last_day)
        candidate = datetime.combine(
            _date(year, month, target_day),
            target_time,
        )
        if candidate <= now:
            # Roll over to next month
            if month == 12:
                year, month = year + 1, 1
            else:
                month += 1
            last_day = calendar.monthrange(year, month)[1]
            target_day = min(dom, last_day)
            candidate = datetime.combine(
                _date(year, month, target_day),
                target_time,
            )
        return candidate

    if frequency == "quarterly":
        # Next quarter-month boundary: months 1, 4, 7, 10
        quarter_months = (1, 4, 7, 10)
        year, month = now.year, now.month
        # Find next quarter boundary >= today
        next_q = next((m for m in quarter_months if m > month), None)
        if next_q is None:
            year += 1
            next_q = 1
        target_day = min(day_of_month or 1, calendar.monthrange(year, next_q)[1])
        return datetime.combine(
            _date(year, next_q, target_day),
            target_time,
        )

    # Unknown frequency - fall back to 1 day out
    return now + timedelta(days=1)


# ── Service ────────────────────────────────────────────────────────────


class BIDashboardsService:
    """Business logic for the BI Dashboards module."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = BIDashboardsRepository(session)

    # ── KPI Registry ───────────────────────────────────────────────

    async def bootstrap_system_kpis(self) -> int:
        """Upsert one ``KPIDefinition`` row per registered system KPI.

        Idempotent - safe to call on every boot. Returns the number of
        KPI rows touched.
        """
        meta_list = _kpis.list_system_kpis()
        for meta in meta_list:
            await self.repo.upsert_kpi_definition(**meta)
        await self.session.flush()
        return len(meta_list)

    async def list_kpi_definitions(
        self,
        *,
        category: str | None = None,
        project_id: uuid.UUID | None = None,
    ) -> list[Any]:
        """List KPI definitions, optionally scoped to one project.

        Args:
            category: Restrict to a single KPI category.
            project_id: Restrict to the project's own definitions plus the
                company-wide ones. ``None`` keeps the whole library.

        Returns:
            KPI definition rows ordered by code.
        """
        return await self.repo.list_kpi_definitions(
            category=category,
            project_id=project_id,
        )

    async def create_custom_kpi(self, payload: KPIDefinitionCreate) -> Any:
        """Register a user-defined KPI from a whitelisted spec.

        The spec is validated here, not at compute time. A definition that
        survives this call is one the evaluator can run; a definition that
        does not survive it tells the caller which part was refused.

        ``formula_ref`` and ``is_system`` are set by the server rather
        than accepted from the payload - see
        :class:`~app.modules.bi_dashboards.schemas.KPIDefinitionCreate`.

        Args:
            payload: The submitted definition.

        Returns:
            The persisted :class:`KPIDefinition` row.

        Raises:
            KPISpecError: The spec is outside the whitelist, or asks for a
                scope its entity cannot carry.
            CustomKPICodeInUse: The code already belongs to a registered
                Python formula or to another definition row.
        """
        spec = _kpi_spec.validate_spec(payload.spec)
        code = payload.code
        # Refused here rather than at compute time, for the same reason the
        # spec itself is: a definition asking for one estimate from an entity
        # whose rows belong to a project would be stored, put on a dashboard,
        # and only then have nowhere to get its number from. The catalog is
        # what answers this, so the answer does not depend on which modules
        # happen to be installed on the machine taking the call.
        if payload.scope == _kpi_spec.SCOPE_ESTIMATE and not _kpi_spec.entity_narrows_to_estimate(spec["entity"]):
            raise _kpi_spec.KPISpecError(
                "spec.entity",
                f"entity '{spec['entity']}' has no estimate of its own, so a KPI over it "
                f"cannot be scoped to one. Its rows belong to a project.",
                value=spec["entity"],
                allowed=sorted(n for n, e in _kpi_spec.ENTITY_CATALOG.items() if e.narrows_to_estimate),
            )
        # A registered formula wins the lookup in ``kpis.compute``, so a
        # custom definition sharing its code would be stored and never
        # consulted. Refuse rather than accept a KPI that cannot run.
        if code in _kpis.KPI_FORMULAS or code in _kpis.SYSTEM_KPI_META:
            raise CustomKPICodeInUse(code, "a built-in KPI formula is registered under this code")
        if await self.repo.get_kpi_definition_by_code(code) is not None:
            raise CustomKPICodeInUse(code, "a KPI definition already exists under this code")
        row = await self.repo.create_custom_kpi_definition(
            code=code,
            name=payload.name,
            description=payload.description,
            formula_ref=_CUSTOM_FORMULA_REF,
            source_modules=_kpi_spec.source_modules_for(spec),
            unit=payload.unit,
            target_default=payload.target_default,
            aggregation=payload.aggregation,
            category=payload.category,
            is_system=False,
            spec_json=spec,
            project_id=payload.project_id,
            scope=payload.scope,
        )
        _safe_publish(
            "bi.kpi.definition_created",
            {
                "kpi_code": code,
                "entity": spec.get("entity"),
                "aggregation": spec.get("aggregation"),
                "project_id": str(payload.project_id) if payload.project_id else None,
                "scope": payload.scope,
            },
        )
        return row

    async def delete_custom_kpi(self, code: str, *, user_id: str) -> None:
        """Delete a custom KPI, refusing while anything still points at it.

        Widgets, alert rules and report definitions hold the code as data
        rather than as a foreign key, so the database would let the row go
        and leave them reading a permanent zero - a dashboard tile that
        looks like a measurement and is not one, or a client-facing PDF
        printing 0.0000. Validation is a first-class part of this
        workflow, so the delete is refused and the refusal names every
        referrer, letting the user repoint or remove them and try again.

        ``user_id`` is required rather than optional, and it is checked
        the way :meth:`create_custom_kpi`'s caller checks the project it
        pins a definition to. Codes are globally unique, so without this
        any holder of ``bi.kpi.write`` could delete a KPI belonging to a
        project they cannot even read. The check runs before the system
        and referrer answers, so a caller who cannot see the project does
        not learn from the error which of those the KPI is.

        Args:
            code: The KPI code to delete.
            user_id: The authenticated caller, access-checked against the
                project the definition is pinned to. A company-wide
                definition carries no project and needs no check.

        Raises:
            CustomKPINotFound: No definition row carries this code.
            CustomKPIIsSystem: The code belongs to a built-in KPI.
            CustomKPIInUse: Something still references it.
            HTTPException: 404 when the caller cannot reach the project
                the definition belongs to.
        """
        row = await self.repo.get_kpi_definition_by_code(code)
        if row is None:
            raise CustomKPINotFound(code)
        if row.project_id is not None:
            from app.dependencies import verify_project_access

            await verify_project_access(row.project_id, user_id, self.session)
        if row.is_system or code in _kpis.KPI_FORMULAS:
            raise CustomKPIIsSystem(code)
        referrers = await self.repo.list_kpi_code_referrers(code)
        # Asked of the whole answer rather than of two named keys: a
        # referrer kind the repository learns about later is then refused
        # by default instead of being collected and silently ignored.
        if any(referrers.values()):
            raise CustomKPIInUse(code, referrers)
        await self.repo.delete_kpi_definition(code)
        _safe_publish("bi.kpi.definition_deleted", {"kpi_code": code})

    async def _refuse_a_reading_this_kpi_does_not_give(self, code: str, boq_id: uuid.UUID | None) -> None:
        """Refuse where the reading asked for and the KPI's own scope disagree.

        Asked for one estimate, three ways a code cannot answer, and all
        three would otherwise return the project's number:

        * it is one of the built-in Python formulas, none of which takes an
          estimate;
        * it is a custom KPI over an entity whose rows belong to a project
          rather than to a bill - ``project``, whose one row per building is
          exactly what makes its area worth having and what stops an
          estimate owning it, and ``cost_item_usage``, whose ledger records
          which project a rate was applied to and not which bill;
        * it is not registered anywhere, in which case the honest answer is
          that there is nothing to scope.

        Asked for a whole project, one way, and it is the direction that is
        easy to leave open: the definition declares ``scope="estimate"``,
        the caller named no estimate, and the spec path answers with a
        zero. A zero is not a refusal. It is a number, it renders like a
        measurement, and under a tile reading "margin per estimate" it says
        the margin is nothing rather than that nobody said which estimate.

        Costs one extra ``load_custom_spec`` on the custom-KPI path, which
        loads the same row again a moment later. Worth it: the alternative
        is threading the definition through :func:`kpis.compute`, and the
        row is a single lookup on a unique index.
        """
        if code in _kpis.KPI_FORMULAS or code in _kpis.SYSTEM_KPI_META:
            if boq_id is not None:
                raise KPIScopeUnavailable(
                    code,
                    "it is a built-in KPI, and those are computed for a project or the whole portfolio",
                )
            return
        loaded = await _kpi_spec.load_custom_spec(self.session, code)
        if loaded is None:
            if boq_id is not None:
                raise CustomKPINotFound(code)
            # An unregistered code that nobody tried to scope keeps the
            # answer it has always given - a zero and a warning out of
            # kpis.compute. Raising here would turn every stale dashboard
            # tile into a 404 on a path that has nothing to do with #447.
            return
        entity = loaded.spec.get("entity", "")
        if boq_id is not None:
            if not _kpi_spec.entity_narrows_to_estimate(entity):
                raise KPIScopeUnavailable(
                    code,
                    f"it reads '{entity}', whose rows belong to a project rather than to one estimate",
                )
            return
        if loaded.scope == _kpi_spec.SCOPE_ESTIMATE:
            raise KPIScopeUnavailable(
                code,
                "it is defined as a per-estimate reading, so it has to be told which estimate",
                asked_for="a whole project",
            )

    async def estimate_owner_project(self, boq_id: uuid.UUID) -> uuid.UUID:
        """The project one estimate belongs to.

        Carries no access check of its own, and the name should not be
        read as one: it answers for any estimate in the database. What the
        caller checks is the project that comes back.

        The access check for an estimate-scoped read has to start here.
        ``boq_id`` is a caller-supplied identifier that ``allowed_project_ids``
        knows nothing about, and the predicate it adds sits alongside a
        project predicate the row already satisfies - so an estimate id from
        a project the caller cannot reach would answer with that project's
        data unless the estimate is resolved to its owner first and the owner
        is the thing that gets checked.

        Raises:
            EstimateNotFound: No such estimate.
        """
        from app.modules.boq.models import BOQ

        owner = (await self.session.execute(select(BOQ.project_id).where(BOQ.id == boq_id))).scalar_one_or_none()
        if owner is None:
            raise EstimateNotFound(boq_id)
        return owner

    async def compute_kpi(
        self,
        code: str,
        *,
        project_id: uuid.UUID | None = None,
        boq_id: uuid.UUID | None = None,
        period_start: _date | None = None,
        period_end: _date | None = None,
        filters: dict[str, Any] | None = None,
        persist: bool = False,
        include_trend: bool = True,
        include_benchmark: bool = True,
        allowed_project_ids: set[uuid.UUID] | None = None,
        viewer: Any = None,
    ) -> KPIComputeResponse:
        """Compute a KPI on-demand.

        Optionally:
            * ``persist``: writes to :class:`KPIValue` for trend history
            * ``include_benchmark``: also returns portfolio median + percentile

        ``allowed_project_ids`` scopes a portfolio call (``project_id is
        None``) to the caller's accessible projects (IDOR defence). It is
        forwarded to the KPI formulas and to the trend-history query so a
        non-admin never aggregates over projects they cannot access. ``None``
        means unrestricted (admin), or a single-project call already gated by
        ``verify_project_access``.

        ``boq_id`` narrows the reading to one estimate. The caller must have
        access-checked the project that estimate belongs to - see
        :meth:`estimate_owner_project`, which is how the router gets it.

        Raises:
            KPIScopeUnavailable: The reading asked for is not the reading
                this KPI gives, in either direction - an estimate from a
                KPI that has none of its own, or no estimate at all from a
                KPI defined per estimate. Loud rather than answered with
                the other scope, because that figure is reachable,
                plausible and not what was asked for.
        """
        await self._refuse_a_reading_this_kpi_does_not_give(code, boq_id)
        result = await _kpis.compute(
            code,
            self.session,
            project_id=project_id,
            period_start=period_start,
            period_end=period_end,
            filters=filters,
            allowed_project_ids=allowed_project_ids,
            boq_id=boq_id,
            viewer=None if persist else viewer,
        )
        now = _now()
        # An unavailable reading is not a snapshot of anything; persisting
        # its placeholder zero would draw a dip in the trend that never happened.
        if persist and result.source_record_count > 0 and result.unavailable_reason is None:
            kv = KPIValue(
                kpi_code=code,
                project_id=project_id,
                boq_id=boq_id,
                period_start=period_start or now.date(),
                period_end=period_end or now.date(),
                value=result.value,
                unit=result.unit,
                computed_at=now,
                source_record_count=result.source_record_count,
            )
            await self.repo.create_kpi_value(kv)
            _safe_publish(
                "bi.kpi.snapshot_written",
                {
                    "kpi_code": code,
                    "value": str(result.value),
                    "unit": result.unit,
                    "project_id": str(project_id) if project_id else None,
                    "boq_id": str(boq_id) if boq_id else None,
                },
            )

        trend: list[dict[str, Any]] = []
        if include_trend:
            history = await self.repo.list_kpi_values(
                code,
                project_id=project_id,
                boq_id=boq_id,
                limit=12,
                allowed_project_ids=allowed_project_ids,
            )
            trend = [
                {
                    "period_start": h.period_start.isoformat(),
                    "period_end": h.period_end.isoformat(),
                    "value": str(h.value),
                }
                for h in history
            ]

        benchmark_data: dict[str, Any] = {}
        if include_benchmark and project_id is not None:
            try:
                benchmark_data = await _kpis.benchmark(
                    code,
                    self.session,
                    project_id=project_id,
                )
            except Exception:
                logger.debug("compute_kpi: benchmark failed", exc_info=True)
                benchmark_data = {}

        return KPIComputeResponse(
            kpi_code=code,
            value=None if result.unavailable_reason else result.value,
            unit=result.unit,
            source_record_count=result.source_record_count,
            unavailable_reason=result.unavailable_reason,
            computed_at=now,
            breakdown=result.breakdown,
            trend=trend,
            benchmark=benchmark_data,
        )

    async def kpi_history(
        self,
        code: str,
        *,
        project_id: uuid.UUID | None = None,
        boq_id: uuid.UUID | None = None,
        limit: int = 12,
        allowed_project_ids: set[uuid.UUID] | None = None,
    ) -> list[KPIHistoryPoint]:
        rows = await self.repo.list_kpi_values(
            code,
            project_id=project_id,
            boq_id=boq_id,
            limit=limit,
            allowed_project_ids=allowed_project_ids,
        )
        return [
            KPIHistoryPoint(
                period_start=r.period_start,
                period_end=r.period_end,
                value=r.value,
                unit=r.unit,
                source_record_count=r.source_record_count,
            )
            for r in rows
        ]

    # ── Dashboards ────────────────────────────────────────────────

    async def create_dashboard(
        self,
        payload: DashboardCreate,
        *,
        owner_user_id: uuid.UUID | None,
    ) -> Dashboard:
        dashboard = Dashboard(
            name=payload.name,
            description=payload.description,
            owner_user_id=owner_user_id,
            scope=payload.scope,
            role_ref=payload.role_ref,
            project_id=payload.project_id,
            layout_json=payload.layout_json,
            is_default=payload.is_default,
            refresh_interval_seconds=payload.refresh_interval_seconds,
            cross_filter_enabled=payload.cross_filter_enabled,
        )
        return await self.repo.create_dashboard(dashboard)

    async def update_dashboard(
        self,
        dashboard_id: uuid.UUID,
        payload: DashboardUpdate,
    ) -> Dashboard | None:
        return await self.repo.update_dashboard(
            dashboard_id,
            **payload.model_dump(exclude_unset=True),
        )

    async def delete_dashboard(self, dashboard_id: uuid.UUID) -> bool:
        return await self.repo.delete_dashboard(dashboard_id)

    async def list_dashboards(
        self,
        *,
        owner_user_id: uuid.UUID | None,
        project_id: uuid.UUID | None = None,
    ) -> list[Dashboard]:
        """List the dashboards a caller can see.

        Args:
            owner_user_id: The caller.
            project_id: When the caller arrived on a project route, the
                project they named. The result is then that project's own
                dashboards plus the company-wide ones; a caller's
                visibility is never widened by naming a project.

        Returns:
            Visible dashboards.
        """
        return await self.repo.list_dashboards_visible_to(
            owner_user_id,
            project_id=project_id,
        )

    async def get_dashboard(
        self,
        dashboard_id: uuid.UUID,
    ) -> Dashboard | None:
        return await self.repo.get_dashboard(dashboard_id)

    # ── Widgets ───────────────────────────────────────────────────

    async def create_widget(
        self,
        payload: WidgetCreate,
    ) -> DashboardWidget | None:
        # Guard: dashboard must exist
        dashboard = await self.repo.get_dashboard(payload.dashboard_id)
        if dashboard is None:
            return None
        config = validate_widget(payload.widget_type, payload.kpi_code, payload.config_json)
        widget = DashboardWidget(
            dashboard_id=payload.dashboard_id,
            widget_type=payload.widget_type,
            kpi_code=payload.kpi_code,
            config_json=config,
            position_x=payload.position_x,
            position_y=payload.position_y,
            width=payload.width,
            height=payload.height,
            order_seq=payload.order_seq,
            drill_path=payload.drill_path,
        )
        return await self.repo.create_widget(widget)

    async def update_widget(
        self,
        widget_id: uuid.UUID,
        payload: WidgetUpdate,
    ) -> DashboardWidget | None:
        changes = payload.model_dump(exclude_unset=True)
        if changes.get("widget_type", "") is None:
            changes.pop("widget_type")
        if {"widget_type", "kpi_code", "config_json"} & changes.keys():
            current = await self.repo.get_widget(widget_id)
            if current is None:
                return None
            changes["config_json"] = validate_widget(
                changes.get("widget_type") or current.widget_type,
                changes.get("kpi_code", current.kpi_code),
                changes["config_json"] if changes.get("config_json") is not None else current.config_json,
            )
        return await self.repo.update_widget(widget_id, **changes)

    async def delete_widget(self, widget_id: uuid.UUID) -> bool:
        return await self.repo.delete_widget(widget_id)

    async def update_widget_snapshot(
        self,
        widget_id: uuid.UUID,
    ) -> dict[str, Any] | None:
        """Recompute the widget's KPI and write a fresh snapshot."""
        widget = await self.repo.get_widget(widget_id)
        if widget is None:
            return None
        if not widget.kpi_code:
            return None
        result = await _kpis.compute(
            widget.kpi_code,
            self.session,
            project_id=widget.config_json.get("project_id") if isinstance(widget.config_json, dict) else None,
            boq_id=_widget_estimate_id(widget),
        )
        now = _now()
        dashboard = await self.repo.get_dashboard(widget.dashboard_id)
        valid_until = now + timedelta(
            seconds=dashboard.refresh_interval_seconds if dashboard else 300,
        )
        payload = {
            "value": str(result.value),
            "unit": result.unit,
            "breakdown": result.breakdown,
            "source_record_count": result.source_record_count,
        }
        snap = await self.repo.write_snapshot(
            widget_id=widget_id,
            value_json=payload,
            computed_at=now,
            valid_until=valid_until,
        )
        return {
            "snapshot_id": str(snap.id),
            "computed_at": now.isoformat(),
            "valid_until": valid_until.isoformat(),
            **payload,
        }

    async def _fresh_snapshot_payload(
        self,
        widget_id: uuid.UUID,
        now: datetime,
    ) -> tuple[Decimal, str | None, dict[str, Any]] | None:
        """Return ``(value, unit, breakdown)`` from a still-valid snapshot.

        Used by :meth:`evaluate_dashboard` to reuse the snapshot
        :meth:`render_dashboard` just wrote for the unfiltered case, so a
        single dashboard open computes each KPI once. Returns ``None`` when
        no fresh snapshot exists (caller then computes live).
        """
        snap = await self.repo.get_latest_snapshot(widget_id)
        if snap is None or snap.valid_until is None:
            return None
        valid_until = snap.valid_until
        if valid_until.tzinfo is None:
            valid_until = valid_until.replace(tzinfo=UTC)
        if valid_until <= now:
            return None
        payload = snap.value_json or {}
        try:
            value = Decimal(str(payload.get("value", "0")))
        except Exception:
            value = Decimal("0")
        unit = payload.get("unit")
        breakdown = payload.get("breakdown", {}) or {}
        return value, unit, breakdown

    async def render_dashboard(
        self,
        dashboard_id: uuid.UUID,
        *,
        allowed_project_ids: set[uuid.UUID] | None = None,
        viewer: Any = None,
    ) -> DashboardRenderResponse | None:
        """Render every widget on a dashboard with its headline KPI value.

        ``allowed_project_ids`` is the caller's accessible-project scope
        (IDOR defence). It is forwarded to every portfolio ``_kpis.compute``
        so a non-admin's widgets only aggregate over projects they can
        access. ``None`` means unrestricted (admin) - the tenant-wide
        portfolio view.

        The shared widget snapshot cache is scope-blind (keyed by widget),
        so it is only read AND written for unrestricted callers. A scoped
        (non-admin) caller always computes live and never serves - nor
        poisons - the admin's tenant-wide snapshot.
        """
        dashboard = await self.repo.get_dashboard(dashboard_id)
        if dashboard is None:
            return None
        widgets = await self.repo.list_widgets(dashboard_id)
        results: list[WidgetRenderResult] = []
        now = _now()
        # The persisted snapshot is keyed by widget id only, so it cannot
        # distinguish a tenant-wide (admin) value from a scoped one. Only
        # unrestricted callers may touch it; a scoped caller bypasses the
        # cache entirely so it never reads an admin-computed aggregate.
        use_snapshot_cache = allowed_project_ids is None
        # Perf (N+1): batch-load the latest snapshot for every widget in one
        # query instead of one SELECT per widget inside the loop below.
        latest_snapshots = await self.repo.get_latest_snapshots_for_widgets(
            [w.id for w in widgets],
        )
        for widget in widgets:
            widget_read = WidgetRead.model_validate(widget)
            value: Decimal | None = None
            unit: str | None = None
            breakdown: dict[str, Any] = {}
            from_cache = False

            # Try cached snapshot first. SQLite returns naive datetimes -
            # assume UTC so the comparison against ``now`` (always tz-aware)
            # doesn't TypeError.
            snap = latest_snapshots.get(widget.id) if use_snapshot_cache else None
            snap_valid_until = (
                snap.valid_until.replace(tzinfo=UTC)
                if snap is not None and snap.valid_until is not None and snap.valid_until.tzinfo is None
                else (snap.valid_until if snap is not None else None)
            )
            if (
                snap is not None
                and snap_valid_until is not None
                and snap_valid_until > now
                and widget.kpi_code is not None
            ):
                payload = snap.value_json or {}
                try:
                    value = Decimal(str(payload.get("value", "0")))
                except Exception:
                    value = Decimal("0")
                unit = payload.get("unit")
                breakdown = payload.get("breakdown", {}) or {}
                from_cache = True
            elif widget.kpi_code is not None:
                # Compute live (portfolio calls scoped to the caller's
                # accessible projects so a non-admin never aggregates across
                # every tenant's projects) + write snapshot for admins only.
                result = await _kpis.compute(
                    widget.kpi_code,
                    self.session,
                    project_id=_pinned_project(dashboard, allowed_project_ids),
                    allowed_project_ids=allowed_project_ids,
                    viewer=viewer,
                )
                value = result.value
                unit = result.unit
                breakdown = result.breakdown
                if use_snapshot_cache:
                    valid_until = now + timedelta(
                        seconds=dashboard.refresh_interval_seconds,
                    )
                    await self.repo.write_snapshot(
                        widget_id=widget.id,
                        value_json={
                            "value": str(result.value),
                            "unit": result.unit,
                            "breakdown": result.breakdown,
                            "source_record_count": result.source_record_count,
                        },
                        computed_at=now,
                        valid_until=valid_until,
                    )

            results.append(
                WidgetRenderResult(
                    widget=widget_read,
                    value=value,
                    unit=unit,
                    breakdown=breakdown,
                    from_cache=from_cache,
                ),
            )

        _safe_publish(
            "bi.dashboard.viewed",
            {
                "dashboard_id": str(dashboard.id),
                "widget_count": len(results),
            },
        )
        from app.modules.bi_dashboards.schemas import DashboardRead

        return DashboardRenderResponse(
            dashboard=DashboardRead.model_validate(dashboard),
            widgets=results,
            rendered_at=now,
        )

    # ── Cross-filter evaluate (Wave 4 / T11) ──────────────────────

    async def evaluate_dashboard(
        self,
        dashboard_id: uuid.UUID,
        *,
        filters: dict[str, Any] | None = None,
        allowed_project_ids: set[uuid.UUID] | None = None,
        viewer: Any = None,
    ) -> DashboardEvaluateResponse | None:
        """Evaluate every widget on a dashboard, optionally cross-filtered.

        When ``cross_filter_enabled`` is False on the dashboard the
        ``filters`` argument is ignored - every widget returns its
        unfiltered headline KPI value, matching :meth:`render_dashboard`'s
        existing static contract.

        When ``cross_filter_enabled`` is True the filter dict is
        propagated to each widget's KPI call. ``project_id`` and
        ``period_start`` / ``period_end`` are first-class - anything else
        is forwarded as ``filters=`` to the KPI formula (each KPI ignores
        keys it doesn't recognise, so unknown keys degrade gracefully).

        ``allowed_project_ids`` is the caller's accessible-project scope
        (IDOR defence): every portfolio (``project_id is None``)
        ``_kpis.compute`` and the chart-history query are restricted to it
        so a non-admin never aggregates over projects they cannot access.
        ``None`` means unrestricted (admin). The scope-blind widget snapshot
        cache is reused only for unrestricted callers, mirroring
        :meth:`render_dashboard`.
        """
        dashboard = await self.repo.get_dashboard(dashboard_id)
        if dashboard is None:
            return None
        widgets = await self.repo.list_widgets(dashboard_id)
        cross_filter = bool(getattr(dashboard, "cross_filter_enabled", False))
        # Snapshot the inputs honestly: the response only echoes filters
        # we actually applied so the UI doesn't show a chip the backend
        # silently ignored.
        applied: dict[str, Any] = dict(filters or {}) if cross_filter and filters else {}

        # Pull project_id / period bounds out as first-class kwargs to
        # ``_kpis.compute`` so they hit the KPI's typed signature rather
        # than the catch-all ``filters`` bag.
        project_id_val: uuid.UUID | None = None
        period_start_val: _date | None = None
        period_end_val: _date | None = None
        kpi_filters: dict[str, Any] = {}
        if applied:
            for key, value in applied.items():
                if key == "project_id" and value:
                    try:
                        project_id_val = value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
                    except Exception:
                        # Unparseable project_id is treated like any other
                        # unknown key - silently dropped, not 500'd.
                        pass
                elif key == "period_start" and value:
                    try:
                        period_start_val = value if isinstance(value, _date) else _date.fromisoformat(str(value))
                    except Exception:
                        pass
                elif key == "period_end" and value:
                    try:
                        period_end_val = value if isinstance(value, _date) else _date.fromisoformat(str(value))
                    except Exception:
                        pass
                else:
                    kpi_filters[key] = value

        now = _now()
        # Perf (audit #7): when no filters narrow the result - the common
        # "just opened the board" case - every widget's unfiltered value is
        # identical to the one ``render_dashboard`` just computed and cached.
        # Reuse that fresh snapshot instead of recomputing each KPI from
        # scratch, so a single dashboard open computes each widget once
        # rather than twice. Any active filter (project/period/extra) makes
        # the cache inapplicable and we fall through to a live compute.
        has_active_filter = bool(project_id_val or period_start_val or period_end_val or kpi_filters)

        # Perf (N+1): chart widgets each need a KPI history series. Many
        # widgets on a board share the same ``kpi_code``, and ``project_id``
        # is constant for this call, so fetch each distinct (kpi_code,
        # project_id) series exactly once up front and look it up in the loop
        # rather than re-querying per widget.
        #
        # Keyed by ``(kpi_code, boq_id)`` rather than by code alone, because
        # two chart widgets can now read the same KPI at different scopes and
        # a per-code cache would hand both of them whichever series was
        # fetched first - a chart drawn under one estimate's title out of
        # another one's numbers.
        chart_series_keys = {
            (w.kpi_code, _widget_estimate_id(w))
            for w in widgets
            if w.kpi_code is not None and w.widget_type in ("line_chart", "bar_chart")
        }
        history_by_kpi: dict[tuple[str, uuid.UUID | None], list[dict[str, Any]]] = {}
        for kpi_code, series_boq_id in chart_series_keys:
            history_rows = await self.repo.list_kpi_values(
                kpi_code,
                project_id=project_id_val,
                boq_id=series_boq_id,
                limit=12,
                allowed_project_ids=allowed_project_ids,
            )
            history_by_kpi[kpi_code, series_boq_id] = [
                {
                    "period_start": h.period_start.isoformat(),
                    "period_end": h.period_end.isoformat(),
                    "value": str(h.value),
                }
                for h in history_rows
            ]

        results: list[WidgetEvaluateResult] = []
        for widget in widgets:
            value: Decimal | None = None
            unit: str | None = None
            breakdown: dict[str, Any] = {}
            if widget.kpi_code is not None:
                cached = None
                # The widget snapshot is scope-blind (admin-computed tenant-
                # wide value), so a scoped (non-admin) caller must never reuse
                # it - it would leak cross-tenant aggregates. Only unrestricted
                # callers read the cache.
                if not has_active_filter and allowed_project_ids is None:
                    cached = await self._fresh_snapshot_payload(widget.id, now)
                if cached is not None:
                    value = cached[0]
                    unit = cached[1]
                    breakdown = cached[2]
                # When cross-filter is OFF we deliberately call compute
                # with NO project/period/filter args. That mirrors the
                # static render path - important for the forward-compat
                # contract: dashboards that haven't opted in must keep
                # returning today's values. The one argument it does pass
                # is the widget's own estimate, which is not a cross-filter
                # input: it is part of what the widget IS, and a widget
                # that says which estimate it reads has to read that one
                # whether or not the dashboard filters.
                elif cross_filter:
                    # Fall back to widget.config_json["project_id"] when the
                    # caller didn't supply one - preserves the per-widget
                    # default project binding used by render_dashboard.
                    effective_project = project_id_val
                    if effective_project is None:
                        effective_project = _config_project(widget, allowed_project_ids)
                    if effective_project is None:
                        effective_project = _pinned_project(dashboard, allowed_project_ids)
                    # A widget points at an estimate the same way it points at
                    # a project: through its own config. There is no caller
                    # override to fall back from, because a dashboard filter
                    # names a project and a project holds several estimates -
                    # "the current estimate" is not a thing the filter bar can
                    # mean.
                    #
                    # Safe without an access check of its own: the reading is
                    # already narrowed by ``allowed_project_ids``, so an
                    # estimate belonging to a project the caller cannot reach
                    # contributes nothing rather than leaking. That is the
                    # opposite of the API path, where the estimate id comes
                    # from the caller and has to be resolved to its owner
                    # before anything is read.
                    effective_estimate = _widget_estimate_id(widget)
                    computation = await _kpis.compute(
                        widget.kpi_code,
                        self.session,
                        project_id=effective_project,
                        period_start=period_start_val,
                        period_end=period_end_val,
                        filters=kpi_filters or None,
                        allowed_project_ids=allowed_project_ids,
                        boq_id=effective_estimate,
                        viewer=viewer,
                    )
                    value = computation.value
                    unit = computation.unit
                    breakdown = computation.breakdown or {}
                else:
                    computation = await _kpis.compute(
                        widget.kpi_code,
                        self.session,
                        project_id=_pinned_project(dashboard, allowed_project_ids),
                        allowed_project_ids=allowed_project_ids,
                        boq_id=_widget_estimate_id(widget),
                        viewer=viewer,
                    )
                    value = computation.value
                    unit = computation.unit
                    breakdown = computation.breakdown or {}

            # Optional ``series`` for line/bar charts - pulled from the
            # KPI history (cheapest source of a time-axis). For non-
            # chart widgets we omit it to keep the payload light. Read from
            # the batch-prefetched cache to avoid an N+1 per chart widget.
            series: list[dict[str, Any]] = []
            if widget.kpi_code is not None and widget.widget_type in ("line_chart", "bar_chart"):
                series = list(history_by_kpi.get((widget.kpi_code, _widget_estimate_id(widget)), []))

            results.append(
                WidgetEvaluateResult(
                    id=widget.id,
                    kpi_code=widget.kpi_code,
                    widget_type=widget.widget_type,
                    value=value,
                    unit=unit,
                    series=series,
                    drill_path=widget.drill_path,
                    breakdown=breakdown,
                ),
            )

        _safe_publish(
            "bi.dashboard.evaluated",
            {
                "dashboard_id": str(dashboard.id),
                "cross_filter_enabled": cross_filter,
                "applied_filter_keys": list(applied.keys()),
            },
        )

        return DashboardEvaluateResponse(
            dashboard_id=dashboard.id,
            cross_filter_enabled=cross_filter,
            applied_filters=applied,
            widgets=results,
            evaluated_at=now,
        )

    # ── Reports ───────────────────────────────────────────────────

    async def create_report(
        self,
        payload: ReportDefinitionCreate,
        *,
        owner_user_id: uuid.UUID | None,
    ) -> ReportDefinition:
        # ``ReportDefinition.code`` is globally UNIQUE. A blind insert on a
        # duplicate code raised an unhandled IntegrityError → 500. Detect
        # the collision up front and return a clean 409 (mirrors how the
        # contacts module reports a unique-key conflict, including the
        # existing id so callers can re-run idempotently).
        existing = await self.repo.get_report_by_code(payload.code)
        if existing is not None:
            from fastapi import HTTPException

            raise HTTPException(
                status_code=409,
                detail=(f"A report definition with code '{payload.code}' already exists (id={existing.id})."),
            )
        report = ReportDefinition(
            code=payload.code,
            name=payload.name,
            description=payload.description,
            owner_user_id=owner_user_id,
            source_modules=payload.source_modules,
            query_spec_json=payload.query_spec_json,
            output_format=payload.output_format,
            template_ref=payload.template_ref,
            scope=payload.scope,
            project_id=payload.project_id,
        )
        return await self.repo.create_report(report)

    async def update_report(
        self,
        report_id: uuid.UUID,
        payload: ReportDefinitionUpdate,
    ) -> ReportDefinition | None:
        return await self.repo.update_report(
            report_id,
            **payload.model_dump(exclude_unset=True),
        )

    async def delete_report(self, report_id: uuid.UUID) -> bool:
        return await self.repo.delete_report(report_id)

    async def list_reports(
        self,
        *,
        owner_user_id: uuid.UUID | None,
        project_id: uuid.UUID | None = None,
    ) -> list[ReportDefinition]:
        """List the report definitions a caller can see.

        Args:
            owner_user_id: The caller.
            project_id: When set, restrict to that project's own reports
                plus the company-wide ones.

        Returns:
            Visible report definitions.
        """
        return await self.repo.list_reports(
            owner_user_id=owner_user_id,
            project_id=project_id,
        )

    async def run_report(
        self,
        report_id: uuid.UUID,
        *,
        schedule_id: uuid.UUID | None = None,
        triggered_by_user_id: uuid.UUID | None = None,
        produce_file: bool = True,
        project_override: uuid.UUID | None = None,
        recipients: list[Any] | None = None,
        locale: str | None = None,
    ) -> ReportRunResponse | None:
        """Run a report definition synchronously, render a file, return URL.

        Persists a :class:`ReportRun` audit row with the file path so
        downloads remain available across requests. ``file_url`` is the
        public-facing path under ``/api/v1/bi-dashboards/report-runs/{id}/file``.
        """
        report = await self.repo.get_report(report_id)
        if report is None:
            return None
        spec = report.query_spec_json or {}
        rows: list[dict[str, Any]] = []
        kpis_to_run: list[str] = list(spec.get("kpis") or [])
        project_id_raw = spec.get("project_id")
        try:
            project_id = uuid.UUID(project_id_raw) if project_id_raw else None
        except Exception:
            project_id = None
        if project_override is not None:
            project_id = project_override
        snapshot = _snapshot.is_snapshot_spec(spec)
        output_format = "pdf" if snapshot else report.output_format

        started_at = _now()
        run = ReportRun(
            report_definition_id=report.id,
            schedule_id=schedule_id,
            triggered_by_user_id=triggered_by_user_id,
            started_at=started_at,
            output_format=output_format,
            status="running",
        )
        self.session.add(run)
        await self.session.flush()

        try:
            if snapshot:
                dashboard_id, project_id = _snapshot.snapshot_target(spec, project_override)
                rows = await _snapshot.snapshot_rows(self.session, dashboard_id, project_id)
                kpis_to_run = []
            for code in kpis_to_run:
                result = await _kpis.compute(
                    code,
                    self.session,
                    project_id=project_id,
                )
                rows.append(
                    {
                        "kpi_code": code,
                        "value": str(result.value),
                        "unit": result.unit,
                        "source_record_count": result.source_record_count,
                        **{f"breakdown__{k}": v for k, v in result.breakdown.items()},
                    },
                )

            # Drill-down rows section: if spec asks for it, append per-KPI
            # detail records below the headline aggregates.
            if spec.get("include_drill_down") and project_id is not None:
                for code in kpis_to_run:
                    detail = await _kpis.drilldown(
                        code,
                        self.session,
                        project_id=project_id,
                        limit=int(spec.get("drill_down_limit") or 25),
                    )
                    for d in detail:
                        rows.append({"_section": f"drill_{code}", **d})

            file_path: str | None = None
            file_size = 0
            if produce_file:
                # reportlab or openpyxl lays out every row, drill-down sections
                # included, and writes the file to disk. That runs in a worker
                # thread so the event loop keeps serving while a report, or a
                # scheduled run of one, renders. The rows are plain dicts here.
                file_path, file_size = await asyncio.to_thread(
                    build_report,
                    output_format=output_format,
                    report_name=report.code or report.name,
                    rows=rows,
                    description=report.description,
                    locale=locale,
                )

            finished_at = _now()
            run.finished_at = finished_at
            run.status = "success"
            run.row_count = len(rows)
            run.file_path = file_path
            run.file_size_bytes = file_size
            await self.session.flush()
            if snapshot and file_path:
                await _snapshot.store_snapshot(
                    self.session,
                    dashboard_id=dashboard_id,
                    project_id=project_id,
                    file_path=file_path,
                    user_id=triggered_by_user_id or report.owner_user_id,
                    include_in_digest=bool(spec.get("include_in_digest")),
                    recipients=recipients,
                )

            file_url = f"/api/v1/bi-dashboards/report-runs/{run.id}/file" if file_path else None

            response = ReportRunResponse(
                report_id=report.id,
                file_url=file_url,
                rows=rows,
                row_count=len(rows),
                output_format=output_format,
                generated_at=finished_at,
            )
            _safe_publish(
                "bi.report.generated",
                {
                    "report_id": str(report.id),
                    "report_code": report.code,
                    "report_run_id": str(run.id),
                    "row_count": len(rows),
                    "file_url": file_url,
                    "recipients": [],
                },
            )
            return response
        except Exception as exc:
            logger.exception(
                "run_report: failed for %s",
                report_id,
            )
            run.status = "failed"
            run.finished_at = _now()
            run.error_message = str(exc)[:1000]
            await self.session.flush()
            raise

    async def get_report_run(
        self,
        run_id: uuid.UUID,
    ) -> ReportRun | None:
        return await self.session.get(ReportRun, run_id)

    # ── Schedules ─────────────────────────────────────────────────

    async def create_schedule(
        self,
        payload: ReportScheduleCreate,
    ) -> ReportSchedule | None:
        report = await self.repo.get_report(payload.report_definition_id)
        if report is None:
            return None
        next_run = compute_next_run_at(
            frequency=payload.frequency,
            time_of_day=payload.time_of_day,
            day_of_week=payload.day_of_week,
            day_of_month=payload.day_of_month,
        )
        schedule = ReportSchedule(
            report_definition_id=payload.report_definition_id,
            frequency=payload.frequency,
            day_of_week=payload.day_of_week,
            day_of_month=payload.day_of_month,
            time_of_day=payload.time_of_day,
            timezone=payload.timezone,
            recipients_json=payload.recipients_json,
            enabled=payload.enabled,
            next_run_at=next_run,
            filter_overrides_json=payload.filter_overrides_json,
            project_id=payload.project_id,
        )
        return await self.repo.create_schedule(schedule)

    async def list_schedules_visible_to(
        self,
        *,
        owner_user_id: uuid.UUID | None,
        project_id: uuid.UUID | None = None,
    ) -> list[ReportSchedule]:
        """Return every schedule attached to a report the caller can see.

        Ownership is inherited from the parent report definition, so we
        first resolve the visible reports (own + shared global/role) and
        then fetch all of their schedules. This keeps the IDOR contract
        the rest of the module enforces: a caller never sees a schedule
        for a report they could not list.

        Args:
            owner_user_id: The caller.
            project_id: When set, the project scope is applied twice, and
                deliberately so. The parent report set is narrowed first,
                which is what stops another project's schedules appearing
                just because they carry no project of their own; then the
                schedules themselves are narrowed, which is what stops a
                schedule someone pinned to another project riding in on a
                company-wide report.

        Returns:
            Visible schedules.
        """
        reports = await self.repo.list_reports(
            owner_user_id=owner_user_id,
            project_id=project_id,
        )
        report_ids = [r.id for r in reports]
        return await self.repo.list_schedules_for_reports(
            report_ids,
            project_id=project_id,
        )

    async def update_schedule(
        self,
        schedule_id: uuid.UUID,
        payload: ReportScheduleUpdate,
    ) -> ReportSchedule | None:
        existing = await self.repo.get_schedule(schedule_id)
        if existing is None:
            return None
        updates = payload.model_dump(exclude_unset=True)
        # Re-compute next_run_at if scheduling fields changed
        if any(k in updates for k in ("frequency", "time_of_day", "day_of_week", "day_of_month")):
            updates["next_run_at"] = compute_next_run_at(
                frequency=updates.get("frequency", existing.frequency),
                time_of_day=updates.get("time_of_day", existing.time_of_day),
                day_of_week=updates.get("day_of_week", existing.day_of_week),
                day_of_month=updates.get("day_of_month", existing.day_of_month),
            )
        return await self.repo.update_schedule(schedule_id, **updates)

    async def run_scheduled_report(
        self,
        schedule_id: uuid.UUID,
    ) -> ReportRunResponse | None:
        schedule = await self.repo.get_schedule(schedule_id)
        if schedule is None:
            return None
        # The schedule's project scopes the run; it used to be stored and ignored.
        response = await self.run_report(
            schedule.report_definition_id,
            schedule_id=schedule.id,
            project_override=schedule.project_id,
            recipients=list(schedule.recipients_json or []),
        )
        now = _now()
        next_run = compute_next_run_at(
            frequency=schedule.frequency,
            time_of_day=schedule.time_of_day,
            day_of_week=schedule.day_of_week,
            day_of_month=schedule.day_of_month,
            base=now,
        )
        await self.repo.update_schedule(
            schedule_id,
            last_run_at=now,
            next_run_at=next_run,
        )
        if response is not None:
            _safe_publish(
                "bi.report.generated",
                {
                    "report_id": str(schedule.report_definition_id),
                    "schedule_id": str(schedule_id),
                    "row_count": response.row_count,
                    "recipients": schedule.recipients_json or [],
                    "file_url": response.file_url,
                },
            )
        return response

    async def enqueue_scheduled_reports(self) -> list[uuid.UUID]:
        """Find all schedules whose ``next_run_at`` is in the past and run
        them, returning the list of schedule IDs that fired.
        """
        now = _now()
        due = await self.repo.list_schedules(due_before=now)
        fired: list[uuid.UUID] = []
        for schedule in due:
            try:
                async with self.session.begin_nested():
                    await self.run_scheduled_report(schedule.id)
                fired.append(schedule.id)
            except Exception:
                logger.exception(
                    "enqueue_scheduled_reports: schedule %s failed",
                    schedule.id,
                )
                # Advance anyway, so a broken schedule fails once per period
                # rather than on every sweeper tick.
                await self.repo.update_schedule(
                    schedule.id,
                    next_run_at=compute_next_run_at(
                        frequency=schedule.frequency,
                        time_of_day=schedule.time_of_day,
                        day_of_week=schedule.day_of_week,
                        day_of_month=schedule.day_of_month,
                        base=now,
                    ),
                )
        return fired

    # ── Alerts ────────────────────────────────────────────────────

    async def create_alert(self, payload: AlertRuleCreate) -> AlertRule:
        """Persist an alert rule, checking its expression on the way in.

        The composite expression is validated here rather than when the
        rule runs, for the same reason a custom KPI spec is (see
        :meth:`create_custom_kpi`): a rule checked at evaluation time
        fails once a cycle forever, in a log nobody is watching, and is
        indistinguishable from a rule that simply has nothing to report.

        Args:
            payload: The submitted rule.

        Returns:
            The persisted :class:`AlertRule` row.

        Raises:
            AlertExpressionError: ``expression_json`` is a tree the
                evaluator could only fail on.
        """
        validate_alert_expression(payload.expression_json)
        alert = AlertRule(
            name=payload.name,
            kpi_code=payload.kpi_code,
            condition=payload.condition,
            threshold_value=payload.threshold_value,
            threshold_unit=payload.threshold_unit,
            severity=payload.severity,
            scope_project_id=payload.scope_project_id,
            recipients_json=payload.recipients_json,
            channels_json=payload.channels_json,
            throttle_seconds=payload.throttle_seconds,
            enabled=payload.enabled,
            expression_json=payload.expression_json,
        )
        return await self.repo.create_alert(alert)

    async def toggle_alert(
        self,
        alert_id: uuid.UUID,
        *,
        enabled: bool,
    ) -> AlertRule | None:
        return await self.repo.update_alert(alert_id, enabled=enabled)

    async def evaluate_alert(
        self,
        alert: AlertRule,
    ) -> bool:
        """Evaluate one alert rule. Return True if it fired this cycle.

        If ``alert.expression_json`` is non-empty, it's evaluated as a
        composite DSL expression (see :mod:`.alert_dsl`). Otherwise the
        legacy single-KPI + threshold path is used.
        """
        now = _now()
        # Throttle check - SQLite can return tz-naive datetimes; normalise
        last_triggered = alert.last_triggered_at
        if last_triggered is not None and last_triggered.tzinfo is None:
            last_triggered = last_triggered.replace(tzinfo=UTC)
        if (
            last_triggered is not None
            and alert.throttle_seconds > 0
            and (now - last_triggered).total_seconds() < alert.throttle_seconds
        ):
            return False

        expression = alert.expression_json or {}
        trace: dict[str, Any] = {}
        triggered = False
        evaluated_value: Decimal | None = None
        evaluated_unit = ""
        cond = alert.condition

        if expression:
            try:
                triggered, trace = await evaluate_alert_expression(
                    expression,
                    self.session,
                    project_id=alert.scope_project_id,
                )
            except Exception:
                logger.exception(
                    "evaluate_alert: DSL evaluation failed for %s",
                    alert.id,
                )
                return False
            # Also compute the headline KPI so the event payload carries a value
            try:
                result = await _kpis.compute(
                    alert.kpi_code,
                    self.session,
                    project_id=alert.scope_project_id,
                )
                evaluated_value = result.value
                evaluated_unit = result.unit
            except Exception:
                pass
        else:
            result = await _kpis.compute(
                alert.kpi_code,
                self.session,
                project_id=alert.scope_project_id,
            )
            evaluated_value = result.value
            evaluated_unit = result.unit
            threshold = alert.threshold_value
            if cond == "above":
                triggered = result.value > threshold
            elif cond == "below":
                triggered = result.value < threshold
            elif cond == "equals":
                triggered = result.value == threshold
            elif cond == "not_equals":
                triggered = result.value != threshold
            elif cond == "changed_by_more_than":
                history = await self.repo.list_kpi_values(
                    alert.kpi_code,
                    project_id=alert.scope_project_id,
                    limit=1,
                )
                if history:
                    delta = abs(result.value - history[0].value)
                    triggered = delta > threshold

        if not triggered:
            return False
        await self.repo.update_alert(alert.id, last_triggered_at=now)
        _safe_publish(
            "bi.alert.triggered",
            {
                "alert_id": str(alert.id),
                "alert_name": alert.name,
                "kpi_code": alert.kpi_code,
                "value": str(evaluated_value) if evaluated_value is not None else "",
                "unit": evaluated_unit,
                "threshold": str(alert.threshold_value),
                "condition": cond if not expression else "composite",
                "severity": alert.severity,
                "scope_project_id": (str(alert.scope_project_id) if alert.scope_project_id else None),
                "recipients": alert.recipients_json or [],
                "channels": alert.channels_json or ["in_app"],
                "trace": trace,
            },
        )
        return True

    async def evaluate_alerts(self) -> int:
        """Iterate all enabled alerts, fire any that breach. Return fired count."""
        alerts = await self.repo.list_alerts(enabled_only=True)
        fired = 0
        for alert in alerts:
            try:
                if await self.evaluate_alert(alert):
                    fired += 1
            except Exception:
                logger.exception(
                    "evaluate_alerts: rule %s raised",
                    alert.id,
                )
        return fired

    # ── Drill-down ────────────────────────────────────────────────

    async def drill_down(
        self,
        code: str,
        *,
        project_id: uuid.UUID | None = None,
        period_start: _date | None = None,
        period_end: _date | None = None,
        filters: dict[str, Any] | None = None,
        depth: int = 1,
        limit: int = 100,
        allowed_project_ids: set[uuid.UUID] | None = None,
        viewer: Any = None,
    ) -> dict[str, Any]:
        """Return underlying records that fed the aggregate.

        Tries the registered :func:`kpis.drilldown` provider first;
        falls back to the breakdown dict + history if no provider is
        registered for the KPI. The aggregate value is also included so
        the UI can show the tile total alongside the row list.

        ``period_start`` / ``period_end`` / ``filters`` are forwarded to
        the KPI formula so the headline aggregate reflects the same scope
        the caller requested - previously these request fields were
        silently dropped, so a period-filtered drill-down returned the
        all-time aggregate, contradicting its own row list.

        ``allowed_project_ids`` scopes a portfolio drill-down
        (``project_id is None``) to the caller's accessible projects (IDOR
        defence) - the aggregate, the provider rows and the history fallback
        all honour it. ``None`` means unrestricted (admin / already-gated
        single project).
        """
        result = await _kpis.compute(
            code,
            self.session,
            project_id=project_id,
            period_start=period_start,
            period_end=period_end,
            filters=filters,
            allowed_project_ids=allowed_project_ids,
            viewer=viewer,
        )
        # Real records from the registered provider
        records: list[dict[str, Any]] = await _kpis.drilldown(
            code,
            self.session,
            project_id=project_id,
            limit=limit,
            allowed_project_ids=allowed_project_ids,
        )
        if not records:
            # Fallback: synthesise rows from the breakdown + history.
            #
            # Every custom KPI lands here - a spec has no registered record
            # provider, so ``drilldown`` returns nothing for it - which
            # makes this the drill-down a custom KPI actually shows. A
            # labelled group carries its name inside ``value``, so a
            # breakdown per estimate arrived as a column of ids with the
            # names buried one level down. The name is a field of the
            # record, beside the id rather than under it, so it reaches
            # every reader of the drill-down and not just the drawer.
            for k, v in (result.breakdown or {}).items():
                record: dict[str, Any] = {"kind": "breakdown", "key": k}
                if isinstance(v, dict) and "label" in v and "value" in v:
                    record["label"] = v["label"]
                    record["value"] = v["value"]
                else:
                    record["value"] = v
                records.append(record)
            history = await self.repo.list_kpi_values(
                code,
                project_id=project_id,
                limit=depth * 12,
                allowed_project_ids=allowed_project_ids,
            )  # project-level: drill-down has no estimate of its own to pass
            for h in history:
                records.append(
                    {
                        "kind": "history",
                        "period_start": h.period_start.isoformat(),
                        "period_end": h.period_end.isoformat(),
                        "value": str(h.value),
                    },
                )
        return {
            "kpi_code": code,
            "records": records,
            "record_count": len(records),
            "aggregate_value": result.value,
            "aggregate_unit": result.unit,
        }

    # ── Benchmark sets ────────────────────────────────────────────

    async def validate_benchmark_definition(
        self,
        kpis: list[str],
        row_filters: list[dict[str, Any]],
        split_by: str | None = None,
    ) -> None:
        """Refuse a set whose KPIs do not exist or whose row filters do not fit them.

        Every KPI must be a preset id or a stored custom KPI code, and every
        row filter must be a whitelisted filter on that KPI's entity, so a
        set can never be saved that would fail, or silently ignore a
        condition, the first time it is read.

        Raises:
            KPISpecError: A row filter does not fit one of the KPIs; the
                path names the KPI.
            UnknownPerformanceKPI: A KPI id names nothing.
        """
        from app.modules.bi_dashboards import performance

        for code in kpis:
            spec = await performance.resolve_spec(self.session, kpi=code, spec=None)
            if spec["aggregation"] == "top_by":
                raise _kpi_spec.KPISpecError(
                    f"kpis.{code}",
                    "'top_by' names a row, not a measure, so it has no per-project value to benchmark.",
                    value=code,
                )
            try:
                performance.with_row_filters(spec, row_filters)
                performance.resolve_split(spec, split_by)
            except _kpi_spec.KPISpecError as exc:
                # Name the KPI the filter did not fit, keep the rest of the rejection.
                exc.path = f"kpis.{code}.{exc.path}"
                raise

    async def list_benchmark_sets(self, *, viewer_user_id: uuid.UUID | None) -> list[BenchmarkSet]:
        return await self.repo.list_benchmark_sets(viewer_user_id=viewer_user_id)

    async def get_visible_benchmark_set(
        self, set_id: uuid.UUID, *, viewer_user_id: uuid.UUID | None
    ) -> BenchmarkSet | None:
        """The set when the viewer owns it or it is shared; ``None`` otherwise.

        A personal set of someone else and a set that does not exist are the
        same ``None``, so a set id leaks nothing.
        """
        row = await self.repo.get_benchmark_set(set_id)
        if row is None:
            return None
        if row.scope == "shared" or (viewer_user_id is not None and row.owner_user_id == viewer_user_id):
            return row
        return None

    async def create_benchmark_set(
        self, payload: BenchmarkSetCreate, *, owner_user_id: uuid.UUID | None
    ) -> BenchmarkSet:
        await self.validate_benchmark_definition(payload.kpis, payload.cohort.row_filters, payload.split_by)
        row = BenchmarkSet(
            name=payload.name,
            description=payload.description,
            owner_user_id=owner_user_id,
            scope=payload.scope,
            kpis_json=list(payload.kpis),
            cohort_json=payload.cohort.model_dump(mode="json"),
            statistic=payload.statistic,
            min_projects=payload.min_projects,
            min_records=payload.min_records,
            convert_units=payload.convert_units,
            split_by=payload.split_by or None,
            reporting_currency=payload.reporting_currency or None,
        )
        return await self.repo.create_benchmark_set(row)

    async def update_benchmark_set(
        self, set_id: uuid.UUID, payload: BenchmarkSetUpdate, *, owner_user_id: uuid.UUID | None
    ) -> BenchmarkSet | None:
        """Apply an edit; ``None`` unless the caller owns the set."""
        row = await self.repo.get_benchmark_set(set_id)
        if row is None or owner_user_id is None or row.owner_user_id != owner_user_id:
            return None
        kpis = payload.kpis if payload.kpis is not None else list(row.kpis_json or [])
        cohort_filters = (
            payload.cohort.row_filters if payload.cohort is not None else (row.cohort_json or {}).get("row_filters", [])
        )
        split_by = row.split_by if payload.split_by is None else (payload.split_by or None)
        await self.validate_benchmark_definition(kpis, cohort_filters, split_by)
        changes = payload.model_dump(exclude_unset=True)
        for key in ("name", "description", "scope", "statistic", "min_projects", "min_records", "convert_units"):
            if key in changes and changes[key] is not None:
                setattr(row, key, changes[key])
        if payload.kpis is not None:
            row.kpis_json = list(payload.kpis)
        if payload.cohort is not None:
            row.cohort_json = payload.cohort.model_dump(mode="json")
        # An empty string clears either; absent leaves it as it was.
        if payload.split_by is not None:
            row.split_by = payload.split_by or None
        if payload.reporting_currency is not None:
            row.reporting_currency = payload.reporting_currency or None
        await self.session.flush()
        return row

    async def delete_benchmark_set(self, set_id: uuid.UUID, *, owner_user_id: uuid.UUID | None) -> bool:
        """Delete a set the caller owns; ``False`` for any other set."""
        row = await self.repo.get_benchmark_set(set_id)
        if row is None or owner_user_id is None or row.owner_user_id != owner_user_id:
            return False
        await self.repo.delete_benchmark_set(row)
        return True

    # ── Saved Filters ─────────────────────────────────────────────

    async def create_filter(
        self,
        payload: SavedFilterCreate,
        *,
        owner_user_id: uuid.UUID | None,
    ) -> SavedFilter:
        sf = SavedFilter(
            name=payload.name,
            owner_user_id=owner_user_id,
            scope=payload.scope,
            module=payload.module,
            filter_json=payload.filter_json,
            is_default=payload.is_default,
            shared_with_user_ids_json=[str(u) for u in (payload.shared_with_user_ids or [])],
            project_id=payload.project_id,
        )
        return await self.repo.create_filter(sf)

    async def list_filters(
        self,
        *,
        owner_user_id: uuid.UUID | None,
        module: str | None = None,
        project_id: uuid.UUID | None = None,
    ) -> list[SavedFilter]:
        """List the saved filters a caller can see.

        Args:
            owner_user_id: The caller.
            module: Restrict to filters saved for one UI module.
            project_id: When set, restrict to that project's own filters
                plus the company-wide ones. Applied to the shared-with-me
                set too, so a share cannot smuggle another project's
                filter back into a project view.

        Returns:
            Visible saved filters, own and shared, de-duplicated.
        """
        rows = await self.repo.list_filters(
            owner_user_id=owner_user_id,
            module=module,
            project_id=project_id,
        )
        if owner_user_id is None:
            return rows
        # Also include filters shared with this user (sqlalchemy can't JSON-
        # contains check portably across sqlite + postgres). Do it in Python.
        shared_rows = await self.repo.list_filters_shared_with(
            owner_user_id,
            module=module,
            project_id=project_id,
        )
        seen_ids = {r.id for r in rows}
        for sr in shared_rows:
            if sr.id not in seen_ids:
                rows.append(sr)
                seen_ids.add(sr.id)
        return rows

    async def share_filter(
        self,
        filter_id: uuid.UUID,
        *,
        owner_user_id: uuid.UUID | None,
        user_ids: list[uuid.UUID],
    ) -> SavedFilter:
        """Add ``user_ids`` to a filter's ``shared_with_user_ids_json``.

        Caller must be the owner (or global admin via the router-level
        ownership check). Idempotent - duplicates are de-duped.
        """
        sf = await self.repo.get_filter(filter_id)
        if sf is None:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail="Filter not found")
        # Only the owner may share. An unowned filter (``owner_user_id`` is
        # NULL - e.g. a seeded global/role filter) has no owner, so no
        # caller passes this check: previously the ``is not None`` guards
        # short-circuited the comparison to False and let any authenticated
        # user share such a filter with arbitrary users (IDOR). 404 (not
        # 403) on denial to avoid leaking filter UUIDs across tenants,
        # matching the module's other single-resource ownership guards.
        if sf.owner_user_id != owner_user_id:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail="Filter not found")
        existing = list(sf.shared_with_user_ids_json or [])
        for uid in user_ids:
            s = str(uid)
            if s not in existing:
                existing.append(s)
        sf.shared_with_user_ids_json = existing
        await self.session.flush()
        _safe_publish(
            "bi.filter.shared",
            {
                "filter_id": str(filter_id),
                "shared_with": [str(u) for u in user_ids],
                "owner_id": str(owner_user_id) if owner_user_id else None,
            },
        )
        return sf

    # ── Widget exports (CSV / SVG) ─────────────────────────────────

    async def export_widget(
        self,
        widget_id: uuid.UUID,
        *,
        format: str,
        allowed_project_ids: set[uuid.UUID] | None = None,
        viewer: Any = None,
    ) -> tuple[str, int] | None:
        """Render a widget as CSV or SVG. Returns ``(path, bytes)``."""
        widget = await self.repo.get_widget(widget_id)
        if widget is None:
            return None
        kpi_code = widget.kpi_code or ""
        if kpi_code:
            estimate_id = _widget_estimate_id(widget)
            result = await _kpis.compute(
                kpi_code,
                self.session,
                project_id=_config_project(widget, allowed_project_ids),
                allowed_project_ids=allowed_project_ids,
                boq_id=estimate_id,
                viewer=viewer,
            )
            # The exported trend has to be the trend of the exported value.
            # Left project-level under an estimate-scoped headline, the CSV
            # would carry one number from one scope and twenty-four from
            # another, and nothing in the file would say so.
            history_rows = await self.repo.list_kpi_values(kpi_code, boq_id=estimate_id, limit=24)
            history = [
                {
                    "period_start": h.period_start.isoformat(),
                    "period_end": h.period_end.isoformat(),
                    "value": str(h.value),
                }
                for h in history_rows
            ]
        else:
            result = _kpis.KPIComputation()
            history = []
        widget_label = kpi_code or f"widget_{widget.id}"
        fmt = (format or "csv").lower()
        if fmt == "csv":
            return export_widget_csv(
                widget_label=widget_label,
                breakdown={**(result.breakdown or {}), "value": str(result.value)},
                history=history,
            )
        if fmt == "svg":
            return export_widget_svg(
                widget_label=widget_label,
                history=history,
                unit=result.unit,
            )
        # PNG would need cairosvg or matplotlib - outside the no-mocks bar.
        # Return SVG so caller can convert client-side if desired.
        return export_widget_svg(
            widget_label=widget_label,
            history=history,
            unit=result.unit,
        )


__all__ = [
    "BIDashboardsService",
    "compute_next_run_at",
]
