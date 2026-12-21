# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Default currency for a request: explicit value, project, then the tenant's market.

Resolution order: an explicit code, the project's currency, the currency of the
tenant's primary market (``market_profile.primary`` -> ``COUNTRY_DEFAULTS``).
``None`` means nothing resolved; the caller keeps its own fallback.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import market_scope as ms
from app.core.i18n_data import COUNTRY_DEFAULTS

logger = logging.getLogger(__name__)


def _code(value: Any) -> str | None:
    code = str(value or "").strip().upper()
    return code if len(code) == 3 and code.isalpha() else None


def country_currency(country: str | None) -> str | None:
    """ISO 4217 code of a country's default currency, ``None`` when unknown."""
    return _code((COUNTRY_DEFAULTS.get((country or "").strip().upper()) or {}).get("currency"))


def profile_currency(metadata: Any) -> str | None:
    """Currency of the primary market in a user's stored market profile."""
    profile = ms.stored_profile(metadata if isinstance(metadata, dict) else None)
    primary = (profile or {}).get("primary") or {}
    return country_currency(primary.get("country"))


async def tenant_currency(session: AsyncSession, payload: dict[str, Any], user_id: str | uuid.UUID) -> str | None:
    """Currency of the tenant's primary market, ``None`` when no profile is saved."""
    try:
        from app.core.market_router import company_holder_id
        from app.modules.users.models import User

        holder = await company_holder_id(session, dict(payload), uuid.UUID(str(user_id)))
        user = await session.get(User, holder)
        return profile_currency(dict(user.metadata_ or {})) if user is not None else None
    except Exception:  # noqa: BLE001 - an unreadable profile must not break the request
        logger.debug("tenant_currency: market profile unreadable", exc_info=True)
        return None


async def project_currency(session: AsyncSession, project_id: uuid.UUID | None) -> str | None:
    """The project's own currency, ``None`` when unset or no project is given."""
    if project_id is None:
        return None
    from app.modules.projects.models import Project

    row = (await session.execute(select(Project.currency).where(Project.id == project_id))).scalar_one_or_none()
    return _code(row)


async def resolve_default_currency(
    session: AsyncSession,
    *,
    explicit: str | None = None,
    project_id: uuid.UUID | None = None,
    payload: dict[str, Any] | None = None,
    user_id: str | uuid.UUID | None = None,
) -> str | None:
    """Explicit code, else project currency, else tenant market currency, else ``None``."""
    code = _code(explicit)
    if code:
        return code
    code = await project_currency(session, project_id)
    if code:
        return code
    if payload is not None and user_id is not None:
        return await tenant_currency(session, payload, user_id)
    return None
