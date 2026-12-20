# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The project's "today".

A project may name an IANA time zone (``Project.timezone``). When it does,
"today" for that project (days without a lost-time injury, the diary's day,
what is overdue) is the calendar day at the site. When it does not, today is
the UTC day, which is what the server always used, so a project that never
sets a zone behaves exactly as before.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

__all__ = [
    "is_valid_timezone",
    "local_day",
    "project_start_of_today",
    "project_today",
    "project_timezone_for",
    "project_today_for",
    "project_zone",
]


def _zone(name: object) -> tzinfo | None:
    if not isinstance(name, str) or not name.strip():
        return None
    try:
        return ZoneInfo(name.strip())
    except Exception:
        return None


def is_valid_timezone(name: str) -> bool:
    """True when ``name`` is an IANA zone this server can resolve."""
    return _zone(name) is not None


def project_zone(project: Any) -> tzinfo | None:
    """The project's zone, or None when unset or unknown.

    ``project`` is a project row (anything with ``timezone``), a zone name, or None.
    """
    name = project if isinstance(project, str) or project is None else getattr(project, "timezone", None)
    return _zone(name)


def local_day(instant: datetime, project: Any = None) -> date:
    """The calendar day ``instant`` falls on at the project's site (UTC when no zone)."""
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=UTC)
    return instant.astimezone(project_zone(project) or UTC).date()


def project_today(project: Any = None, *, now: datetime | None = None) -> date:
    """Today's calendar day for ``project``: local when it has a zone, UTC otherwise."""
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    zone = project_zone(project)
    return current.astimezone(zone or UTC).date()


def project_start_of_today(project: Any = None, *, now: datetime | None = None) -> datetime:
    """The project's today in the stored calendar-day form (midnight UTC of that day).

    A date-only field stored as a timestamp is overdue once it is before this.
    """
    day = project_today(project, now=now)
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


async def project_timezone_for(session: Any, project_id: uuid.UUID | str | None) -> str | None:
    """The stored zone name of a project known only by id, or None."""
    if project_id is None:
        return None
    from sqlalchemy import select

    from app.modules.projects.models import Project

    try:
        pid = project_id if isinstance(project_id, uuid.UUID) else uuid.UUID(str(project_id))
    except ValueError:
        return None
    return (await session.execute(select(Project.timezone).where(Project.id == pid))).scalar_one_or_none()


async def project_today_for(session: Any, project_id: uuid.UUID | str | None, *, now: datetime | None = None) -> date:
    """:func:`project_today` for a project known only by id. Unknown id -> UTC day."""
    return project_today(await project_timezone_for(session, project_id), now=now)
