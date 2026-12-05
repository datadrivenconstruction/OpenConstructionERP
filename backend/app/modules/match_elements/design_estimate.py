# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Estimate a design revision: session per project, auto-estimate, revision-to-revision sync.

One ``design`` match session per project follows the revision chain. Estimating a
newer revision re-points that session: groups keep their identity per
``type_key`` + layer, applied positions take the new quantity unless a person
changed it (position quantity differs from ``metadata.model_quantity``), and a
type missing from the new revision drops to zero unless overridden; positions are
never deleted. Matches, chosen work items and rates stay as they are, so manual
re-matches survive. Large revisions run auto-estimate on the job queue.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.match_elements import schemas
from app.modules.match_elements.models import MatchGroup, MatchSession

logger = logging.getLogger(__name__)

JOB_KIND = "match_elements.design_auto_estimate"
# Above this many match groups the estimate runs as a background job.
BACKGROUND_GROUPS = 150
ACTIVE_JOB_STATUSES = frozenset({"pending", "started", "retry", "running"})
# Placeholder job id written before commit so a second request sees the run at once.
PENDING = "pending"
# A placeholder older than this is a crashed submit, not a run.
PENDING_TTL = timedelta(minutes=10)
# An active job row untouched for this long belongs to a worker that died.
JOB_STALE_AFTER = timedelta(hours=1)
# The running handler touches its job row this often so a long run is never stale.
JOB_HEARTBEAT_EVERY = 60.0


def _dec(v: Any) -> Decimal | None:
    try:
        return Decimal(str(v))
    except (InvalidOperation, TypeError, ValueError):
        return None


async def _revision(db: AsyncSession, project_id: uuid.UUID, revision_id: uuid.UUID):
    from app.modules.design.imported import is_import_record
    from app.modules.design.models import DesignRevision
    from app.modules.design.revisions import UPLOADING

    rev = await db.get(DesignRevision, revision_id)
    if rev is None or rev.project_id != project_id:
        raise HTTPException(status_code=404, detail="design_revision_not_found")
    if rev.status == UPLOADING:
        raise HTTPException(status_code=409, detail="design_revision_uploading")
    if is_import_record(rev.manifest):
        # A wrapped converter import has no package to read groups from.
        raise HTTPException(status_code=422, detail="design_revision_has_no_package")
    return rev


async def design_session(db: AsyncSession, project_id: uuid.UUID) -> MatchSession | None:
    return (
        (
            await db.execute(
                select(MatchSession)
                .where(MatchSession.project_id == project_id, MatchSession.source == "design")
                .order_by(MatchSession.created_at.desc(), MatchSession.id.desc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )


async def _lock_project(db: AsyncSession, project_id: uuid.UUID) -> None:
    """Serialize design estimates per project until commit (a no-op on SQLite).

    An advisory lock, not a row lock on the project: other writes to the project go on meanwhile.
    """
    from sqlalchemy import text

    if (await db.connection()).dialect.name != "postgresql":
        return
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"design_estimate:{project_id}"}
    )


async def running_job_id(db: AsyncSession, sess: MatchSession) -> str | None:
    """The session's background auto-estimate job while it is pending or running."""
    from app.core.job_run import JobRun

    meta = sess.metadata_ or {}
    job_id = meta.get("auto_estimate_job_id")
    if not job_id:
        return None
    if job_id == PENDING:
        try:
            since = datetime.fromisoformat(str(meta.get("auto_estimate_pending_at")))
        except ValueError:
            return None
        return PENDING if datetime.now(UTC) - since < PENDING_TTL else None
    try:
        job = await db.get(JobRun, uuid.UUID(str(job_id)))
    except ValueError:
        return None
    active = job is not None and job.status in ACTIVE_JOB_STATUSES and not job_is_stale(job)
    return str(job_id) if active else None


def job_is_stale(job) -> bool:
    seen = job.updated_at or job.started_at or job.created_at
    if seen is None:
        return False
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=UTC)
    return datetime.now(UTC) - seen > JOB_STALE_AFTER


def mark_pending(sess: MatchSession) -> None:
    sess.metadata_ = {
        **(sess.metadata_ or {}),
        "auto_estimate_job_id": PENDING,
        "auto_estimate_pending_at": datetime.now(UTC).isoformat(),
    }


def clear_job_id(sess: MatchSession, job_id: str | None = None) -> None:
    """Drop the job id; with ``job_id``, only that job's id or a placeholder."""
    meta = dict(sess.metadata_ or {})
    current = meta.get("auto_estimate_job_id")
    if current and (job_id is None or current in (job_id, PENDING)):
        meta.pop("auto_estimate_job_id")
        meta.pop("auto_estimate_pending_at", None)
        sess.metadata_ = meta


async def sync_positions(db: AsyncSession, sess: MatchSession, live_keys: set[str]) -> dict[str, int]:
    """Move applied positions to the session's current revision; overrides are kept."""
    from app.modules.boq.models import Position
    from app.modules.boq.service import BOQService, _compute_total
    from app.modules.match_elements.service import _group_quantity_in, _provenance

    svc = BOQService(db)
    stats = {"moved": 0, "kept_override": 0, "missing": 0, "unmeasurable": 0}
    groups = (
        (
            await db.execute(
                select(MatchGroup).where(
                    MatchGroup.session_id == sess.id,
                    MatchGroup.status == "applied",
                    MatchGroup.boq_position_id.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    for g in groups:
        pos = await db.get(Position, g.boq_position_id)
        if pos is None:
            continue
        meta = dict(pos.metadata_ or {})
        flags = set(meta.get("design_flags") or []) - {"missing_in_revision", "unit_unmeasurable"}
        current = _dec(pos.quantity)
        last = _dec(meta.get("model_quantity"))
        overridden = last is not None and current is not None and current != last
        if g.group_key in live_keys:
            new_q = _group_quantity_in(g.quantities, pos.unit)
            if new_q is None:
                # No quantity to carry: drop to zero like a missing type, keep the flag.
                new_q = 0.0
                flags.add("unit_unmeasurable")
                stats["unmeasurable"] += 1
        else:
            new_q = 0.0
            flags.add("missing_in_revision")
            stats["missing"] += 1
        # Provenance follows the revision even when the quantity is the person's.
        prov = _provenance(sess, g, None)
        prov["cost_item_code"] = (meta.get("provenance") or {}).get("cost_item_code")
        prov["confirmed_by"] = (meta.get("provenance") or {}).get("confirmed_by", prov["confirmed_by"])
        meta["provenance"] = prov
        if new_q is not None:
            qs = f"{new_q:.4f}"
            meta["model_quantity"] = qs
            if overridden:
                flags.add("quantity_override")
                stats["kept_override"] += 1
            else:
                flags.discard("quantity_override")
                await svc.position_repo.update_fields(pos.id, quantity=qs, total=_compute_total(qs, pos.unit_rate))
                pos.quantity = qs
                stats["moved"] += 1
        meta["design_flags"] = sorted(flags)
        pos.metadata_ = meta
        pos.cad_element_ids = list(prov.get("element_ids") or [])
        if sess.bim_model_id:
            pos.cad_model_id = str(sess.bim_model_id)
    await db.flush()
    return stats


async def prepare(
    db: AsyncSession,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    user_id: uuid.UUID | None,
) -> tuple[MatchSession, dict[str, int] | None]:
    """Create or re-point the project's design session at ``revision_id`` and rebuild its groups."""
    from app.modules.match_elements.service import get_service
    from app.modules.match_elements.sources.design_adapter import DesignPackageMissing

    rev = await _revision(db, project_id, revision_id)
    service = get_service()
    await _lock_project(db, project_id)
    sess = await design_session(db, project_id)
    if sess is None:
        try:
            async with db.begin_nested():
                read = await service.create_session(
                    db,
                    schemas.SessionCreate(
                        project_id=project_id,
                        bim_model_id=rev.bim_model_id,
                        source="design",
                        design_revision_id=rev.id,
                        name=f"Design revision {rev.number}",
                    ),
                    created_by=user_id,
                )
            sess = await db.get(MatchSession, read.id)
        except IntegrityError:
            # Another request created it first (unique per project): follow that one.
            sess = await design_session(db, project_id)
            if sess is None:
                raise
    if await running_job_id(db, sess):
        # rebuild_groups would delete groups under the running auto-estimate.
        raise HTTPException(status_code=409, detail="design_estimate_running")
    sess.metadata_ = {**(sess.metadata_ or {}), "design_revision_id": str(rev.id)}
    sess.bim_model_id = rev.bim_model_id
    sess.name = f"Design revision {rev.number}"
    try:
        await service.rebuild_groups(db, sess.id)
        live = {e.id for e in await service._adapter("design", db, sess).iter_elements(project_id=project_id)}
    except DesignPackageMissing as exc:
        raise HTTPException(status_code=422, detail=f"design_package_unreadable: {exc}") from exc
    stats = await sync_positions(db, sess, live)
    await db.flush()
    return sess, stats


async def _heartbeat(job_id: str) -> None:
    from sqlalchemy import update

    from app.core.job_run import JobRun
    from app.database import async_session_factory

    while True:
        await asyncio.sleep(JOB_HEARTBEAT_EVERY)
        try:
            async with async_session_factory() as db:
                await db.execute(
                    update(JobRun).where(JobRun.id == uuid.UUID(job_id)).values(updated_at=datetime.now(UTC))
                )
                await db.commit()
        except Exception:
            logger.warning("design estimate heartbeat failed", exc_info=True)


async def run_job(
    session_id: uuid.UUID, user_id: uuid.UUID | None, request: dict[str, Any], job_id: str | None = None
) -> dict[str, Any]:
    from app.database import async_session_factory
    from app.modules.match_elements.service import get_service

    beat = asyncio.create_task(_heartbeat(job_id)) if job_id else None
    try:
        async with async_session_factory() as db:
            out = await get_service().auto_estimate(
                db, session_id, schemas.AutoEstimateRequest(**request), user_id
            )  # fmt: skip
            await db.commit()
    finally:
        if beat is not None:
            beat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await beat
        if job_id:
            async with async_session_factory() as db:
                sess = await db.get(MatchSession, session_id)
                if sess is not None:
                    clear_job_id(sess, job_id)
                    await db.commit()
    return out.model_dump(mode="json")


async def handle_job(job_run, payload: dict[str, Any]) -> dict[str, Any]:
    """Job-queue handler; progress is the service's auto-estimate progress."""
    user = payload.get("user_id")
    return await run_job(
        uuid.UUID(payload["session_id"]),
        uuid.UUID(user) if user else None,
        dict(payload.get("request") or {}),
        str(job_run.id) if getattr(job_run, "id", None) else None,
    )


def register_handler() -> None:
    from app.core.job_runner import register_handler as register

    register(JOB_KIND, handle_job)


async def submit(sess: MatchSession, revision_id: uuid.UUID, user_id: uuid.UUID | None, request: dict) -> str:
    from app.core.job_runner import submit_job

    job = await submit_job(
        JOB_KIND,
        {
            "session_id": str(sess.id),
            "revision_id": str(revision_id),
            "user_id": str(user_id) if user_id else None,
            "request": request,
        },
    )
    return str(job.id)
