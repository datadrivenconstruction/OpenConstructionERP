# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Design <-> approval-routes wiring and the CDE numbering hook.

Target kinds ``design_approval_point`` and ``design_release`` (decision 14).
A terminal outcome (approved, rejected or cancelled) reaches here and is
applied once, only to the instance the row started (rule 22: whoever the
route entitles decides; four-eyes is re-checked on the decider). A cancelled
route returns the row to its editable state. ``DesignService.catch_up_approvals``
applies the same outcome on read when this subscriber did not run.

Same constraints as the governance subscribers: an isolated session,
PostgreSQL only (a second writer on SQLite would deadlock the request),
fail-soft.
"""

from __future__ import annotations

import logging
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import select

from app.core.events import Event, event_bus
from app.database import async_session_factory

logger = logging.getLogger(__name__)

CHECKER_NAME = "design_management.numbering"


async def _can_open_isolated_session() -> bool:
    try:
        async with async_session_factory() as probe:
            dialect = getattr(getattr(probe.get_bind(), "dialect", None), "name", "") or ""
        return dialect == "postgresql"
    except Exception:
        return False


def _uuid(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except (ValueError, TypeError):
        return None


async def handle_route_event(data: dict, *, decision: str, session_factory=None) -> None:
    """Apply one terminal route outcome to the approval point or release it targets."""
    kind = data.get("target_kind")
    if kind not in ("design_approval_point", "design_release"):
        return
    target_id = _uuid(data.get("target_id"))
    if target_id is None:
        return
    factory = session_factory or async_session_factory
    if session_factory is None and not await _can_open_isolated_session():
        return
    try:
        async with factory() as session:
            from app.modules.design_management.service import DesignService

            svc = DesignService(session)
            apply = svc.apply_approval_verdict if kind == "design_approval_point" else svc.apply_release_verdict
            await apply(target_id, _uuid(data.get("instance_id")), decision=decision, decided_by=data.get("decided_by"))
            await session.commit()
    except Exception:
        # Fail-soft towards the route (its decision is already committed), loud in the log:
        # the row stays waiting until the next list read catches it up.
        logger.warning("design: %s %s was not applied to %s", kind, decision, target_id, exc_info=True)


async def _on_completed(event: Event) -> None:
    await handle_route_event(event.data or {}, decision="approved")


async def _on_rejected(event: Event) -> None:
    await handle_route_event(event.data or {}, decision="rejected")


async def _on_cancelled(event: Event) -> None:
    await handle_route_event(event.data or {}, decision="cancelled")


def register_design_subscribers() -> None:
    """Wire the approval-route subscribers of this module; safe to call on every startup.

    ``subscribe_once`` is the whole idempotency. A flag kept on the bus object
    would outlive the handlers when the bus is emptied or restored, and the
    module would then never subscribe again.
    """
    event_bus.subscribe_once("approval_routes.instance.completed", _on_completed)
    event_bus.subscribe_once("approval_routes.instance.rejected", _on_rejected)
    event_bus.subscribe_once("approval_routes.instance.cancelled", _on_cancelled)
    for name in COMPLETENESS_TRIGGERS:
        event_bus.subscribe_once(name, _on_sheet_change)


async def numbering_checker(session: Any, project_id: uuid.UUID, code: str, parts: dict[str, Any]):
    from app.modules.design_management.service import DesignService

    return await DesignService(session).check_container_code(project_id, code, parts)


async def numbering_governs(session: Any, project_id: uuid.UUID) -> bool:
    """A project with a design setup numbers its containers by the pinned scheme."""
    from app.modules.design_management.service import DesignService

    return await DesignService(session).get_setup(project_id) is not None


def register_numbering_hook() -> None:
    from app.core.cde_naming import register_container_code_checker
    from app.core.wbs_rules import register_wbs_checker

    register_container_code_checker(CHECKER_NAME, numbering_checker, governs=numbering_governs)
    register_wbs_checker(WBS_CHECKER_NAME, wbs_checker)


WBS_CHECKER_NAME = "design_management.wbs"


async def wbs_checker(session: Any, project_id: uuid.UUID):
    from app.modules.design_management.service import DesignService

    return await DesignService(session).wbs_tree_violations(project_id)


# ── sheet-set completeness ────────────────────────────────────────────────

#: Events after which a package may have gained, lost or changed a sheet. The bus matches
#: exact names; these are the container and revision events CDE and this module publish.
COMPLETENESS_TRIGGERS = (
    "cde.container.promoted",
    "cde.container.published",
    "cde.revision.published",
    "design_management.drawing.created",
    "design_management.drawing.updated",
    "design_management.drawing.superseded",
)
ISSUE_CHECKER_NAME = "design_management.completeness"


async def handle_sheet_change(data: dict, *, session_factory=None) -> bool:
    """Re-evaluate the project's packages in a session of its own; fail-soft, PostgreSQL only."""
    project_id = _uuid(data.get("project_id"))
    if project_id is None:
        return False
    factory = session_factory or async_session_factory
    if session_factory is None and not await _can_open_isolated_session():
        return False
    try:
        async with factory() as session:
            from app.modules.design_management.models import DesignSetup
            from app.modules.design_management.sheets import SheetSetService

            known = await session.execute(select(DesignSetup.id).where(DesignSetup.project_id == project_id))
            if known.first() is None:
                return False
            await SheetSetService(session).refresh(project_id)
            await session.commit()
            return True
    except Exception:
        logger.warning("design: completeness of project %s was not refreshed", project_id, exc_info=True)
        return False


async def _on_sheet_change(event: Event) -> None:
    await handle_sheet_change(event.data or {})


async def completeness_issue_checker(session: Any, project_id: uuid.UUID, revision_ids: list, context: dict):
    """A transmittal outside a design release: an incomplete package warns or refuses, as the setup says."""
    from app.core.issue_checks import IssueFinding
    from app.modules.design_management.sheets import SheetSetService

    if (context.get("metadata") or {}).get("design_release_id"):
        return []  # the release already ran the same gate
    result = await SheetSetService(session).gate(project_id, revision_ids)
    if result["mode"] == "off" or not result["incomplete"]:
        return []
    severity = "error" if result["mode"] == "block" else "warning"
    return [
        IssueFinding(
            "package_incomplete",
            severity,
            {"package": p["code"], "missing": p["missing"], "wrong_status": p["wrong_status"]},
        )
        for p in result["incomplete"]
    ]


_LATE_SWEPT_ON: dict[str, date] = {}


async def refresh_late_sheets(session, now: datetime) -> None:
    """Once a day, re-evaluate projects with a sheet due by today so the cached ``late`` and the KPI follow the calendar."""
    day = now.date()
    if _LATE_SWEPT_ON.get("day") == day:
        return
    from app.modules.design_management.models import DesignExpectedSheet
    from app.modules.design_management.sheets import SheetSetService

    stmt = select(DesignExpectedSheet.project_id).where(DesignExpectedSheet.due_date <= day.isoformat()).distinct()
    for project_id in (await session.execute(stmt)).scalars().all():
        async with session.begin_nested():
            await SheetSetService(session).refresh(project_id, today=day)
    _LATE_SWEPT_ON["day"] = day


def register_late_sweep() -> None:
    try:
        from app.modules.deadlines.sweeper import register_sweep_hook
    except ImportError:  # deadlines module not installed
        return
    register_sweep_hook("design_management.late_sheets", refresh_late_sheets)


def register_issue_checker() -> None:
    from app.core.issue_checks import register_issue_checker as register

    register(ISSUE_CHECKER_NAME, completeness_issue_checker)
