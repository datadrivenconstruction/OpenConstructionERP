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

import logging
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.match_elements import schemas
from app.modules.match_elements.models import MatchGroup, MatchSession

logger = logging.getLogger(__name__)

JOB_KIND = "match_elements.design_auto_estimate"
# Above this many match groups the estimate runs as a background job.
BACKGROUND_GROUPS = 150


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
                .order_by(MatchSession.created_at.desc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )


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
    sess = await design_session(db, project_id)
    if sess is None:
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
    else:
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


async def run_job(session_id: uuid.UUID, user_id: uuid.UUID | None, request: dict[str, Any]) -> dict[str, Any]:
    from app.database import async_session_factory
    from app.modules.match_elements.service import get_service

    async with async_session_factory() as db:
        out = await get_service().auto_estimate(
            db, session_id, schemas.AutoEstimateRequest(**request), user_id
        )  # fmt: skip
        await db.commit()
    return out.model_dump(mode="json")


async def handle_job(job_run, payload: dict[str, Any]) -> dict[str, Any]:
    """Job-queue handler; progress is the service's auto-estimate progress."""
    user = payload.get("user_id")
    return await run_job(
        uuid.UUID(payload["session_id"]), uuid.UUID(user) if user else None, dict(payload.get("request") or {})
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
