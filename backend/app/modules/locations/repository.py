# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project locations data access."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.locations.models import LocationSettings, ProjectLocation

# Tables whose rows carry a nullable ``location_id``. Constants, never caller input.
REFERENCING_TABLES: dict[str, str] = {
    "ncr": "oe_ncr_ncr",
    "punch_item": "oe_punchlist_item",
    "rfi": "oe_rfi_rfi",
    "inspection": "oe_inspections_inspection",
    "as_built": "oe_cc_asbuilt_record",
    "progress_entry": "oe_progress_entry",
    "progress_plan": "oe_progress_plan",
    "photo": "oe_documents_photo",
}


class LocationRepository:
    """Data access for locations and their settings."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, location_id: uuid.UUID) -> ProjectLocation | None:
        return await self.session.get(ProjectLocation, location_id)

    async def list_for_project(self, project_id: uuid.UUID) -> list[ProjectLocation]:
        stmt = (
            select(ProjectLocation)
            .where(ProjectLocation.project_id == project_id)
            .order_by(ProjectLocation.sort_order, ProjectLocation.code)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def by_code(self, project_id: uuid.UUID, code: str) -> ProjectLocation | None:
        stmt = select(ProjectLocation).where(ProjectLocation.project_id == project_id, ProjectLocation.code == code)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def codes(self, project_id: uuid.UUID) -> set[str]:
        stmt = select(ProjectLocation.code).where(ProjectLocation.project_id == project_id)
        return {row[0] for row in (await self.session.execute(stmt)).all()}

    async def add(self, location: ProjectLocation) -> ProjectLocation:
        self.session.add(location)
        await self.session.flush()
        return location

    async def delete(self, location: ProjectLocation) -> None:
        await self.session.delete(location)
        await self.session.flush()

    async def reference_counts(self, location_ids: list[uuid.UUID]) -> dict[str, int]:
        """How many records of each kind point at any of ``location_ids``."""
        if not location_ids:
            return {}
        counts: dict[str, int] = {}
        ids = [str(i) for i in location_ids]
        for kind, table in REFERENCING_TABLES.items():
            stmt = text(f"SELECT count(*) FROM {table} WHERE CAST(location_id AS TEXT) = ANY(:ids)")  # noqa: S608
            count = int((await self.session.execute(stmt, {"ids": ids})).scalar_one())
            if count:
                counts[kind] = count
        return counts

    async def count(self, project_id: uuid.UUID) -> int:
        stmt = select(func.count()).select_from(ProjectLocation).where(ProjectLocation.project_id == project_id)
        return int((await self.session.execute(stmt)).scalar_one())

    async def get_settings(self, project_id: uuid.UUID) -> LocationSettings | None:
        stmt = select(LocationSettings).where(LocationSettings.project_id == project_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()
