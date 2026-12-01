# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project locations ORM models.

Tables:
    oe_locations_location  - one node of the site > building > level > zone/room/grid area tree
    oe_locations_settings  - per-project location policy (code preset, evidence rule, auto writeback)

The class is ``ProjectLocation`` because ``schedule_advanced`` already maps a ``Location`` on the
same declarative base. Records in other modules point here through a plain nullable ``location_id``
column with no foreign key, so this module stays a leaf that other modules may run without.
"""

import uuid
from decimal import Decimal

from sqlalchemy import JSON, Boolean, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import GUID, Base

LOCATION_KINDS = ("site", "building", "level", "zone", "room", "grid_area")

# A child sits strictly deeper than its parent. Rooms and grid areas share a rank: either may
# hang under a level or a zone, never under each other.
KIND_RANK = {"site": 0, "building": 1, "level": 2, "zone": 3, "room": 4, "grid_area": 4}


class ProjectLocation(Base):
    """A place on the project: site, building, level, zone, room or grid area."""

    __tablename__ = "oe_locations_location"
    __table_args__ = (
        UniqueConstraint("project_id", "code", name="uq_locations_location_project_code"),
        Index("ix_locations_location_project_parent", "project_id", "parent_id"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_projects_project.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey("oe_locations_location.id", ondelete="CASCADE"),
        nullable=True,
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="zone")
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Outline on a drawing sheet: the document, its 1-based page, and the polygon as [[x, y], ...]
    # in page coordinates normalised to 0..1 so it survives any render scale.
    sheet_document_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    sheet_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    polygon: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # Mapping to model elements: a storey name, a saved BIM element group, or an explicit set.
    bim_storey: Mapped[str | None] = mapped_column(String(255), nullable=True)
    bim_group_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    bim_element_ids: Mapped[list] = mapped_column(  # type: ignore[assignment]
        JSON, nullable=False, default=list, server_default="[]"
    )
    # The takt zone this location was imported from; the takt row itself is left untouched.
    takt_location_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    area_sqm: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    metadata_: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        "metadata", JSON, nullable=False, default=dict, server_default="{}"
    )

    def __repr__(self) -> str:
        return f"<ProjectLocation {self.code} ({self.kind})>"


class LocationSettings(Base):
    """Per-project location policy."""

    __tablename__ = "oe_locations_settings"

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_projects_project.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    preset: Mapped[str] = mapped_column(String(32), nullable=False, default="iso19650", server_default="iso19650")
    require_progress_evidence: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    auto_writeback: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
