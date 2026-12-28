# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Tell the people behind a tender package that a firm submitted its offer or declined to bid.

Told are the package's buyer and estimator and whoever sent the firm its link,
as far as they can still open the project; when none of them can, the
project's managers. In-app and by e-mail, each through the person's own
notification preferences. The text never carries an amount, and for a sealed
package it does not name the firm either.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import Event, event_bus
from app.database import async_session_factory
from app.modules.notifications._site_register_subscribers import (
    _as_uuid,
    _deliver,
    _existing,
    _flush_outbox,
    _holder_or_managers,
    _project_name,
    pick_recipients,
)

logger = logging.getLogger(__name__)

BID_RECEIVED_EVENT = "tendering.bid.received"
BID_DECLINED_EVENT = "tendering.bid.declined"


async def _with_project_access(
    session: AsyncSession, user_ids: list[uuid.UUID], project_id: uuid.UUID
) -> list[uuid.UUID]:
    """The ids that may open the project: its owner, its members and administrators."""
    from app.modules.projects.access import project_access  # noqa: PLC0415
    from app.modules.users.models import User  # noqa: PLC0415

    admins = set(
        (await session.execute(select(User.id).where(User.id.in_(user_ids), User.role == "admin"))).scalars().all()
    )
    allowed = []
    for uid in user_ids:
        facts = (await project_access(session, [project_id], uid)).get(project_id)
        if facts is not None and (facts.owner_id == uid or facts.is_member or uid in admins):
            allowed.append(uid)
    return allowed


async def bid_recipients(session: AsyncSession, package: Any, invited_by: object) -> list[uuid.UUID]:
    """Who hears about an offer or a decline on this package."""
    named = await _existing(session, pick_recipients([package.buyer_id, package.estimator_id, invited_by]))
    holders = await _with_project_access(session, named, package.project_id)
    return await _holder_or_managers(session, holders, package.project_id, actor=None)


async def _on_bid_received(event: Event) -> None:
    """``tendering.bid.received`` -> the people responsible for the package."""
    data = event.data or {}
    bid_id = _as_uuid(data.get("bid_id"))
    invitation_id = _as_uuid(data.get("invitation_id"))
    if bid_id is None:
        return
    outbox: list[tuple[str, dict[str, Any]]] = []
    try:
        from app.modules.tendering.models import TenderBid, TenderBidInvitation, TenderPackage  # noqa: PLC0415
        from app.modules.tendering.sealed import SealedTenderService  # noqa: PLC0415

        async with async_session_factory() as session:
            bid = await session.get(TenderBid, bid_id)
            package = await session.get(TenderPackage, bid.package_id) if bid is not None else None
            if bid is None or package is None:
                return
            invitation = await session.get(TenderBidInvitation, invitation_id) if invitation_id else None
            recipients = await bid_recipients(session, package, invitation.created_by if invitation else None)
            if not recipients:
                return
            context = {"package": package.name, "project": await _project_name(session, package.project_id)}
            body_key = "notifications.tendering.bid_received_sealed.body"
            if await SealedTenderService(session).get(package.id) is None:
                context["company"] = bid.company_name
                body_key = "notifications.tendering.bid_received.body"
            await _deliver(
                session,
                event_type=BID_RECEIVED_EVENT,
                notification_type="tender_bid_received",
                user_ids=recipients,
                title_key="notifications.tendering.bid_received.title",
                body_key=body_key,
                context=context,
                entity_type="tender_package",
                entity_id=str(package.id),
                action_url=f"/tendering?package={package.id}",
                metadata={"bid_id": str(bid_id)},
                project_id=package.project_id,
                outbox=outbox,
            )
            await session.commit()
    except Exception:
        logger.warning("notifications: _on_bid_received failed", exc_info=True)
        return
    _flush_outbox(outbox)


async def _on_bid_declined(event: Event) -> None:
    """``tendering.bid.declined`` -> the people responsible for the package."""
    invitation_id = _as_uuid((event.data or {}).get("invitation_id"))
    if invitation_id is None:
        return
    outbox: list[tuple[str, dict[str, Any]]] = []
    try:
        from app.modules.tendering.models import TenderBidInvitation, TenderPackage  # noqa: PLC0415
        from app.modules.tendering.sealed import SealedTenderService  # noqa: PLC0415

        async with async_session_factory() as session:
            invitation = await session.get(TenderBidInvitation, invitation_id)
            package = await session.get(TenderPackage, invitation.package_id) if invitation is not None else None
            if invitation is None or package is None or invitation.declined_at is None:
                return
            recipients = await bid_recipients(session, package, invitation.created_by)
            if not recipients:
                return
            context = {"package": package.name, "project": await _project_name(session, package.project_id)}
            body_key = "notifications.tendering.bid_declined_sealed.body"
            if await SealedTenderService(session).get(package.id) is None:
                context["company"] = invitation.company_name
                body_key = "notifications.tendering.bid_declined.body"
            await _deliver(
                session,
                event_type=BID_DECLINED_EVENT,
                notification_type="tender_bid_declined",
                user_ids=recipients,
                title_key="notifications.tendering.bid_declined.title",
                body_key=body_key,
                context=context,
                entity_type="tender_package",
                entity_id=str(package.id),
                action_url=f"/tendering?package={package.id}",
                metadata={"invitation_id": str(invitation_id)},
                project_id=package.project_id,
                outbox=outbox,
            )
            await session.commit()
    except Exception:
        logger.warning("notifications: _on_bid_declined failed", exc_info=True)
        return
    _flush_outbox(outbox)


def register_tender_notification_subscribers() -> None:
    """Wire the offer and decline notifications onto the event bus."""
    event_bus.subscribe_once(BID_RECEIVED_EVENT, _on_bid_received)
    event_bus.subscribe_once(BID_DECLINED_EVENT, _on_bid_declined)
