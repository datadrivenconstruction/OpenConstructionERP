# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data access for site walks and their capture points."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.photos.models import PhotoSiteWalk, PhotoSiteWalkPoint


class WalksRepository:
    """Queries of the walk tables. Every list is bounded by the caller's limit."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_walk(self, walk_id: uuid.UUID) -> PhotoSiteWalk | None:
        return await self.session.get(PhotoSiteWalk, walk_id)

    async def get_point(self, point_id: uuid.UUID) -> PhotoSiteWalkPoint | None:
        return await self.session.get(PhotoSiteWalkPoint, point_id)

    async def list_walks(
        self,
        project_id: uuid.UUID,
        *,
        route_key: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> tuple[list[PhotoSiteWalk], int]:
        where: list[Any] = [PhotoSiteWalk.project_id == project_id]
        if route_key:
            where.append(PhotoSiteWalk.route_key == route_key)
        if date_from is not None:
            where.append(PhotoSiteWalk.walk_date >= date_from)
        if date_to is not None:
            where.append(PhotoSiteWalk.walk_date <= date_to)
        stmt = (
            select(PhotoSiteWalk)
            .where(*where)
            .order_by(PhotoSiteWalk.walk_date.desc(), PhotoSiteWalk.created_at.desc(), PhotoSiteWalk.id)
            .offset(offset)
            .limit(limit)
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        total = (await self.session.execute(select(func.count()).select_from(PhotoSiteWalk).where(*where))).scalar()
        return rows, int(total or 0)

    async def points(self, walk_id: uuid.UUID) -> list[PhotoSiteWalkPoint]:
        stmt = (
            select(PhotoSiteWalkPoint)
            .where(PhotoSiteWalkPoint.walk_id == walk_id)
            .order_by(PhotoSiteWalkPoint.seq, PhotoSiteWalkPoint.created_at, PhotoSiteWalkPoint.id)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def point_stats(self, walk_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, int]]:
        """``{walk_id: {points, captured, issues}}`` for a page of walks."""
        if not walk_ids:
            return {}
        stmt = select(PhotoSiteWalkPoint.walk_id, PhotoSiteWalkPoint.photo_id, PhotoSiteWalkPoint.issues).where(
            PhotoSiteWalkPoint.walk_id.in_(walk_ids)
        )
        out: dict[uuid.UUID, dict[str, int]] = {wid: {"points": 0, "captured": 0, "issues": 0} for wid in walk_ids}
        for walk_id, photo_id, issues in (await self.session.execute(stmt)).all():
            row = out[walk_id]
            row["points"] += 1
            row["captured"] += 1 if photo_id is not None else 0
            row["issues"] += len(issues or [])
        return out

    async def route_sizes(self, project_id: uuid.UUID, route_keys: list[str]) -> dict[str, int]:
        if not route_keys:
            return {}
        stmt = (
            select(PhotoSiteWalk.route_key, func.count())
            .where(PhotoSiteWalk.project_id == project_id, PhotoSiteWalk.route_key.in_(route_keys))
            .group_by(PhotoSiteWalk.route_key)
        )
        return {key: int(n) for key, n in (await self.session.execute(stmt)).all()}

    async def station_history(self, project_id: uuid.UUID, route_key: str, station: str) -> list[dict[str, Any]]:
        """Every capture of ``station`` on walks of ``route_key``, with the walk's date and title."""
        stmt = (
            select(PhotoSiteWalkPoint, PhotoSiteWalk.walk_date, PhotoSiteWalk.title)
            .join(PhotoSiteWalk, PhotoSiteWalk.id == PhotoSiteWalkPoint.walk_id)
            .where(
                PhotoSiteWalk.project_id == project_id,
                PhotoSiteWalk.route_key == route_key,
                PhotoSiteWalkPoint.station == station,
            )
            .limit(500)
        )
        return [
            {
                "walk_id": point.walk_id,
                "walk_date": walk_date,
                "walk_title": title,
                "created_at": point.created_at,
                "point": point,
            }
            for point, walk_date, title in (await self.session.execute(stmt)).all()
        ]

    async def walk_dates(
        self, project_ids: set[uuid.UUID] | None, start: date, end: date, *, completed_only: bool = True
    ) -> list[date]:
        stmt = select(PhotoSiteWalk.walk_date).where(PhotoSiteWalk.walk_date >= start, PhotoSiteWalk.walk_date <= end)
        if project_ids is not None:
            stmt = stmt.where(PhotoSiteWalk.project_id.in_(project_ids))
        if completed_only:
            stmt = stmt.where(PhotoSiteWalk.status == "completed")
        return [d for (d,) in (await self.session.execute(stmt)).all()]

    async def walk_point_rows(
        self, project_ids: set[uuid.UUID] | None, start: date, end: date
    ) -> list[tuple[Any, list[Any]]]:
        """``(photo_id, issues)`` of the points of walks dated in ``[start, end]``."""
        stmt = (
            select(PhotoSiteWalkPoint.photo_id, PhotoSiteWalkPoint.issues)
            .join(PhotoSiteWalk, PhotoSiteWalk.id == PhotoSiteWalkPoint.walk_id)
            .where(PhotoSiteWalk.walk_date >= start, PhotoSiteWalk.walk_date <= end)
        )
        if project_ids is not None:
            stmt = stmt.where(PhotoSiteWalk.project_id.in_(project_ids))
        return [(photo_id, list(issues or [])) for photo_id, issues in (await self.session.execute(stmt)).all()]
