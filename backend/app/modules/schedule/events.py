# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Schedule event handlers - bridge field reports into the 4D progress log.

Subscribes to ``fieldreports.report.submitted`` and converts each
``schedule_progress`` payload entry into a :class:`ScheduleProgressEntry`
via :class:`ScheduleProgressService`. Closes the workflow gap where a
foreman would mark "Activity 12 → 70%" on a field report and the
schedule module showed it stuck at 0% because nothing copied the value
across.

Module is auto-imported by the module loader when ``oe_schedule`` is
loaded (see ``module_loader._load_module`` → ``events.py``).

Idempotency
-----------
``ScheduleProgressEntry`` is append-only - re-firing the event WILL
record additional history rows. We de-duplicate at the application
boundary by stamping each accepted entry's ``metadata.report_id`` on
the activity itself; subsequent fires for the same (report, task) pair
short-circuit. This keeps the audit log honest without losing real
duplicate-submit incidents.

Failure mode
------------
Errors are logged and swallowed - the field-report submission must not
fail because the schedule integration choked. Foreman → progress is
already best-effort once it leaves the truck.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from app.core.events import Event, _log_failures, event_bus
from app.database import async_session_factory
from app.modules.schedule.models import Activity, Schedule
from app.modules.schedule.service_4d import ScheduleProgressService

logger = logging.getLogger(__name__)


def _coerce_percent(value: object) -> float | None:
    """Coerce a JSON-loaded numeric/string into a 0..100 float, or None."""
    if value is None:
        return None
    try:
        pct = float(str(value))
    except (TypeError, ValueError):
        return None
    if pct < 0.0 or pct > 100.0:
        return None
    return pct


async def _on_field_report_submitted(event: Event) -> None:
    """Schedule progress-rollup work as a detached task.

    See ``procurement/events.py`` for the same SQLite-deadlock-avoidance
    rationale: the publisher is still inside its request transaction
    when ``event_bus.publish`` returns, so a synchronous handler that
    opens a second writer would block on the single-writer lock.

    Failures inside the detached coroutine are surfaced via
    :func:`app.core.events._log_failures` so they hit the logs at WARNING
    (previously silent).
    """
    _log_failures(
        _record_schedule_progress(event),
        name="schedule.field_report_progress_rollup",
    )


async def _record_schedule_progress(event: Event) -> None:
    data = event.data or {}
    report_id_raw = data.get("report_id")
    progress = data.get("schedule_progress")
    submitted_by_raw = data.get("submitted_by")
    report_project_id = str(data.get("project_id") or "")
    report_date = str(data.get("report_date") or "") or None

    if not report_id_raw or not isinstance(progress, list) or not progress:
        return

    submitted_by: uuid.UUID | None
    try:
        submitted_by = uuid.UUID(str(submitted_by_raw)) if submitted_by_raw else None
    except (ValueError, AttributeError):
        submitted_by = None

    try:
        async with async_session_factory() as session:
            service = ScheduleProgressService(session)
            recorded = 0
            skipped_idempotent = 0
            for raw in progress:
                if not isinstance(raw, dict):
                    continue
                task_id_raw = raw.get("task_id")
                if not task_id_raw:
                    continue
                try:
                    task_id = uuid.UUID(str(task_id_raw))
                except (ValueError, AttributeError):
                    logger.warning(
                        "fieldreports.report.submitted: invalid task_id %r - skipped",
                        task_id_raw,
                    )
                    continue

                pct = _coerce_percent(raw.get("progress_percent"))
                if pct is None:
                    logger.warning(
                        "fieldreports.report.submitted: bad progress_percent %r for task=%s - skipped",
                        raw.get("progress_percent"),
                        task_id,
                    )
                    continue

                # Idempotency: stamp the activity with the (report_id, task_id)
                # pair we've already accepted. Re-firing the event for the
                # same report skips the duplicate roll-forward.
                activity = await session.get(Activity, task_id)
                if activity is None:
                    logger.warning(
                        "fieldreports.report.submitted: activity %s not found - skipped",
                        task_id,
                    )
                    continue

                # A report may only move activities of its own project: the
                # task ids come from a metadata blob the author typed.
                owner = await session.get(Schedule, activity.schedule_id)
                if owner is None or str(owner.project_id) != report_project_id:
                    logger.warning(
                        "fieldreports.report.submitted: activity %s is outside the report's project - skipped",
                        task_id,
                    )
                    continue

                act_md: dict[str, Any] = activity.metadata_ if isinstance(activity.metadata_, dict) else {}
                accepted_reports = act_md.get("field_report_progress") or []
                if not isinstance(accepted_reports, list):
                    accepted_reports = []
                if str(report_id_raw) in accepted_reports:
                    skipped_idempotent += 1
                    continue

                # Actual dates default to the report date: the day work first
                # showed progress, and the day it reached 100 %.
                start_date = raw.get("actual_start_date")
                if not start_date and pct > 0 and _coerce_percent(activity.progress_pct) in (None, 0.0):
                    start_date = report_date
                finish_date = raw.get("actual_finish_date") or (report_date if pct >= 100 else None)

                try:
                    await service.record(
                        task_id=task_id,
                        progress_percent=pct,
                        notes=str(raw.get("notes") or "") or None,
                        device="api",
                        recorded_by_user_id=submitted_by,
                        actual_start_date=start_date,
                        actual_finish_date=finish_date,
                    )
                except (LookupError, ValueError) as exc:
                    logger.warning(
                        "fieldreports.report.submitted: record() rejected task=%s pct=%s: %s",
                        task_id,
                        pct,
                        exc,
                    )
                    continue

                # Merge over the metadata as .record() left it, not the copy
                # read before it: .record() can write keys of its own (the
                # milestone announcement marker), and the old copy would
                # erase them. Append the report_id and re-flush.
                accepted_reports = list(accepted_reports) + [str(report_id_raw)]
                current_md = activity.metadata_ if isinstance(activity.metadata_, dict) else {}
                activity.metadata_ = {**current_md, "field_report_progress": accepted_reports}
                recorded += 1

            await session.commit()
            logger.info(
                "Field report progress applied: report=%s recorded=%d skipped_idempotent=%d",
                report_id_raw,
                recorded,
                skipped_idempotent,
            )
    except Exception:
        logger.exception(
            "fieldreports.report.submitted handler failed for report=%s "
            "- field report submission itself was unaffected",
            report_id_raw,
        )


event_bus.subscribe_once("fieldreports.report.submitted", _on_field_report_submitted)


async def _on_strength_reached(event: Event) -> None:
    """``site_sensors.strength.reached`` -> pending strike suggestion on the linked activity."""
    data = event.data or {}
    if not data.get("schedule_activity_id"):
        return
    from app.modules.schedule.sensor_links import record_strike_suggestion

    try:
        async with async_session_factory() as session:
            if await record_strike_suggestion(session, data) is not None:
                await session.commit()
    except Exception:
        logger.exception("site_sensors.strength.reached handler failed for strip=%s", data.get("strip_id"))


event_bus.subscribe_once("site_sensors.strength.reached", _on_strength_reached)


# ── Activities follow the bill's quantities ─────────────────────────────────


def _quantity_change(data: dict[str, Any]) -> tuple[bool, Any]:
    """Whether a position event may move a quantity, and the old value when it says."""
    changes = data.get("changes")
    if not isinstance(changes, dict) or not changes:
        return True, None
    if "propagated_from" in changes:
        return True, None
    entry = changes.get("quantity")
    if entry is None:
        return False, None
    return True, entry.get("old") if isinstance(entry, dict) else None


async def _on_bill_position_updated(event: Event) -> None:
    """``boq.position.updated`` -> rescale linked activities and reflow, detached."""
    data = event.data or {}
    raw = data.get("position_id")
    moves, old_quantity = _quantity_change(data)
    if not raw or not moves:
        return
    try:
        position_id = uuid.UUID(str(raw))
    except ValueError:
        return
    _log_failures(_follow_quantity(position_id, old_quantity), name="schedule.boq_quantity_followup")


async def _follow_quantity(position_id: uuid.UUID, old_quantity: Any) -> None:
    from app.modules.schedule.boq_followup import follow_position_quantity

    try:
        async with async_session_factory() as session:
            await follow_position_quantity(session, position_id, old_quantity)
            await session.commit()
    except Exception:
        logger.exception("boq.position.updated schedule follow-up failed for position=%s", position_id)


event_bus.subscribe_once("boq.position.updated", _on_bill_position_updated)
