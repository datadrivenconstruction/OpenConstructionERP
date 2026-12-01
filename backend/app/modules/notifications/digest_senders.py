# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Delivery of a rendered digest: e-mail, in-app and the chat messengers.

A messenger channel posts through the connectors on the Integrations page
(``IntegrationConfig``): a person's own for a personal digest, the project's
for a project digest. The platform keeps no messenger credentials of its own.
``send_to_connector`` is the one seam to the connector helpers, so tests
replace it rather than the network.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notifications.digest_content import MESSENGER_CHANNELS, RenderedDigest

logger = logging.getLogger(__name__)


async def send_to_connector(config: Any, title: str, message: str, action_url: str | None) -> bool:
    """Send one message through one ``IntegrationConfig``; ``False`` on any failure."""
    from app.modules.integrations.notification_bridge import _send_to_connector

    return await _send_to_connector(config, title, message, action_url)


async def user_connectors(session: AsyncSession, user_id: uuid.UUID, channel: str) -> list[Any]:
    """The person's own active connectors of one type (not project-scoped ones)."""
    from app.modules.integrations.models import IntegrationConfig

    stmt = select(IntegrationConfig).where(
        IntegrationConfig.user_id == user_id,
        IntegrationConfig.integration_type == channel,
        IntegrationConfig.is_active.is_(True),
        IntegrationConfig.project_id.is_(None),
    )
    return list((await session.execute(stmt)).scalars().all())


async def project_connectors(session: AsyncSession, project_id: uuid.UUID, ids: list[str]) -> list[Any]:
    """The project's chosen active connectors, only those scoped to this project."""
    from app.modules.integrations.models import IntegrationConfig

    wanted: list[uuid.UUID] = []
    for raw in ids or []:
        try:
            wanted.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    if not wanted:
        return []
    stmt = select(IntegrationConfig).where(
        IntegrationConfig.id.in_(wanted),
        IntegrationConfig.project_id == project_id,
        IntegrationConfig.is_active.is_(True),
        IntegrationConfig.integration_type.in_(MESSENGER_CHANNELS),
    )
    return list((await session.execute(stmt)).scalars().all())


async def _post(config: Any, digest: RenderedDigest, action_url: str | None) -> bool:
    itype = (getattr(config, "integration_type", "") or "").lower()
    # WhatsApp templates take one short line, the others the full text.
    message = digest.compact if itype == "whatsapp" else digest.text
    try:
        return bool(await send_to_connector(config, digest.subject, message, action_url))
    except Exception:
        logger.warning("digest: connector %s failed", getattr(config, "id", "?"), exc_info=True)
        return False


async def send_messenger(
    session: AsyncSession, user_id: uuid.UUID, channel: str, digest: RenderedDigest, action_url: str | None
) -> bool:
    """Post a personal digest to every active connector of ``channel``; True if any accepted it."""
    sent = False
    for config in await user_connectors(session, user_id, channel):
        sent = await _post(config, digest, action_url) or sent
    return sent


async def send_project_messengers(
    session: AsyncSession, project_id: uuid.UUID, ids: list[str], digest: RenderedDigest, action_url: str | None
) -> int:
    """Post a project digest to the project's connectors; returns how many accepted it."""
    accepted = 0
    for config in await project_connectors(session, project_id, ids):
        if await _post(config, digest, action_url):
            accepted += 1
    return accepted


async def send_email(
    session: AsyncSession,
    user_id: uuid.UUID,
    digest: RenderedDigest,
    *,
    locale: str | None,
    base_url: str,
    unsubscribe_url: str | None,
) -> bool:
    """Mail the digest to the person; unsubscribe link in the body and in ``List-Unsubscribe``."""
    from app.core.email import EmailMessage, get_email_service
    from app.modules.notifications.email_render import render_notification_email
    from app.modules.users.models import User

    user = await session.get(User, user_id)
    if user is None or not user.is_active or user.deleted_at is not None or not user.email:
        return False
    html_body = render_notification_email(
        locale=locale,
        recipient_name=user.full_name,
        subject=digest.subject,
        body_text=digest.text,
        action_url="/notifications",
        base_url=base_url,
    )
    headers = {}
    if unsubscribe_url:
        headers = {
            "List-Unsubscribe": f"<{unsubscribe_url}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        }
    result = await get_email_service().send(
        EmailMessage(
            to=user.email, subject=digest.subject, html_body=html_body, headers=headers, tags=["notification", "digest"]
        )
    )
    return bool(result.ok)


async def send_inapp(session: AsyncSession, user_id: uuid.UUID, digest: RenderedDigest) -> bool:
    """Leave the digest in the person's bell as one notification.

    The row is written directly, without the ``notification.created`` event:
    the connector bridge forwards every such event to the person's chat, and
    the digest has its own messenger channels.
    """
    from app.modules.notifications.models import Notification

    session.add(
        Notification(
            user_id=user_id,
            notification_type="notifications.digest",
            title_key="notifications.digest.title",
            body_key="notifications.digest.body",
            body_context={"count": digest.count, "channel": "digest"},
            action_url="/notifications",
            metadata_={"digest_text": digest.text, "subject": digest.subject},
        )
    )
    await session.flush()
    return True
