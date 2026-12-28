# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""No mail to other people on behalf of a demo login.

A demo login is open to anybody without a password, so whatever it may mail,
anybody may mail from our address. A route that only sends mail refuses it
with :func:`refuse_demo_mail`; an action that also changes a record still runs
and asks :func:`sender_is_demo` before the mail part.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.demo_accounts import is_demo_account
from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.dependencies import CurrentUserId, SessionDep


async def sender_is_demo(session: AsyncSession, user_id: Any) -> bool:
    """True when ``user_id`` is a demo login; False for nobody and for background runs."""
    from app.modules.users.models import User

    if not user_id:
        return False
    try:
        key = uuid.UUID(str(user_id))
    except ValueError:
        return False
    return is_demo_account((await session.execute(select(User.email).where(User.id == key))).scalar_one_or_none())


def demo_mail_message() -> str:
    """Why nothing was sent, in the caller's language."""
    return translate("errors.demo_mail", locale=get_locale())


async def refuse_demo_mail(user_id: CurrentUserId, session: SessionDep) -> None:
    """Route dependency: 403 for a demo login."""
    if await sender_is_demo(session, user_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, demo_mail_message())
