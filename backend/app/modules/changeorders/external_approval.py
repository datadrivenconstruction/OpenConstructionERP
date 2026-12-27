# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Change orders that were approved outside the platform and recorded here afterwards.

The approval itself happened elsewhere, so the order carries the original date in
``approved_at`` (every report that places a change in a period reads that column)
and no user in ``approved_by``. Who approved it, the evidence, who recorded it
and when are kept under ``metadata.external_approval``. Only
``ChangeOrderService.record_external_approval`` writes that key: it is dropped
from whatever a client sends.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

EXTERNAL_APPROVAL_KEY = "external_approval"

#: Claims in these statuses carry an issued certificate.
CERTIFIED_CLAIM_STATUSES: tuple[str, ...] = ("certified", "paid")


def without_external_approval(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """Client metadata with the reserved key taken out."""
    return {k: v for k, v in (metadata or {}).items() if k != EXTERNAL_APPROVAL_KEY}


def external_approval_of(order: Any) -> dict[str, Any] | None:
    """The outside approval of a decided order, or ``None`` for one approved here."""
    if getattr(order, "status", None) not in ("approved", "executed"):
        return None
    metadata = getattr(order, "metadata_", None)
    found = metadata.get(EXTERNAL_APPROVAL_KEY) if isinstance(metadata, dict) else None
    return dict(found) if isinstance(found, dict) else None


async def today_for_user(session: AsyncSession, user_id: str) -> date:
    """The calendar day it is for this user, UTC when their zone is unknown."""
    from app.modules.users.models import User  # noqa: PLC0415

    now = datetime.now(UTC)
    try:
        name = (await session.execute(select(User.timezone).where(User.id == uuid.UUID(str(user_id))))).scalar()
        return now.astimezone(ZoneInfo(name)).date() if name else now.date()
    except (ValueError, KeyError, OSError):
        return now.date()


async def project_documents(
    session: AsyncSession, project_id: uuid.UUID, document_ids: list[uuid.UUID]
) -> list[dict[str, str]]:
    """The named documents that belong to this project, as id and name."""
    from app.modules.documents.models import Document  # noqa: PLC0415

    if not document_ids:
        return []
    rows = await session.execute(
        select(Document.id, Document.name).where(Document.id.in_(document_ids), Document.project_id == project_id)
    )
    names = {row.id: row.name for row in rows.all()}
    return [{"id": str(i), "name": names[i]} for i in dict.fromkeys(document_ids) if i in names]


async def is_own_order(session: AsyncSession, order: Any, user_id: str) -> bool:
    """Whether this user created or ever submitted the order.

    The author is the actor of the creation entry in the audit log. An order
    without one may be anybody's, so it counts as the user's own. Submissions are
    read from the log too: one sent back to draft keeps its submitter.
    """
    from app.core.audit_log import ActivityLog  # noqa: PLC0415

    rows = (
        await session.execute(
            select(ActivityLog.action, ActivityLog.actor_id).where(
                ActivityLog.entity_type == "change_order",
                ActivityLog.entity_id == str(order.id),
                or_(ActivityLog.action == "created", ActivityLog.to_status == "submitted"),
            )
        )
    ).all()
    if not any(row.action == "created" and row.actor_id for row in rows):
        return True
    involved = {str(row.actor_id) for row in rows if row.actor_id} | {str(order.submitted_by or "")}
    return str(user_id) in involved


async def closed_periods(
    session: AsyncSession, project_id: uuid.UUID, contract_id: str | None, approved_on: date
) -> list[dict[str, str]]:
    """What is already certified or closed on or after the original approval date.

    A certificate whose period ends on or after that day would have listed the
    change; an accounting ledger locked through that day would have posted it.
    """
    from app.modules.accounting_sync.models import AccountingConnection  # noqa: PLC0415
    from app.modules.contracts.models import Contract, ProgressClaim  # noqa: PLC0415
    from app.modules.contracts.periods import parse_iso_day  # noqa: PLC0415

    found: list[dict[str, str]] = []
    try:
        linked = uuid.UUID(str(contract_id)) if contract_id else None
    except ValueError:
        linked = None
    if linked is not None:
        claims = await session.execute(
            select(ProgressClaim)
            .join(Contract, Contract.id == ProgressClaim.contract_id)
            .where(
                ProgressClaim.contract_id == linked,
                Contract.project_id == project_id,
                ProgressClaim.status.in_(CERTIFIED_CLAIM_STATUSES),
            )
            .order_by(ProgressClaim.period_to, ProgressClaim.claim_number)
        )
        for claim in claims.scalars().all():
            end = claim.period_to or parse_iso_day(claim.period_end, bound="end")
            if end is not None and end >= approved_on:
                found.append(
                    {
                        "kind": "payment_application",
                        "id": str(claim.id),
                        "label": claim.claim_number or "",
                        "period_to": end.isoformat(),
                    }
                )
    ledgers = await session.execute(
        select(AccountingConnection)
        .where(AccountingConnection.lock_date.is_not(None))
        .order_by(AccountingConnection.name)
    )
    for ledger in ledgers.scalars().all():
        covered = [str(p) for p in ledger.project_ids or []]
        if ledger.lock_date >= approved_on and (not covered or str(project_id) in covered):
            found.append(
                {
                    "kind": "ledger",
                    "id": str(ledger.id),
                    "label": ledger.name,
                    "period_to": ledger.lock_date.isoformat(),
                }
            )
    return found


__all__ = [
    "CERTIFIED_CLAIM_STATUSES",
    "EXTERNAL_APPROVAL_KEY",
    "closed_periods",
    "external_approval_of",
    "is_own_order",
    "project_documents",
    "today_for_user",
    "without_external_approval",
]
