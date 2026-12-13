# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Menu Studio ORM models.

Tables:
    oe_menu_studio_version  - one published company menu (schema ``oe.menu/1``).
                              The live menu is the highest version of a tenant;
                              a restore publishes an old payload as a new version.
    oe_menu_studio_template - a saved menu a company can start from again.
"""

import uuid

from sqlalchemy import JSON, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import GUID, Base


class MenuVersion(Base):
    """One published company menu."""

    __tablename__ = "oe_menu_studio_version"
    __table_args__ = (
        UniqueConstraint("tenant_id", "version", name="uq_menu_studio_version_tenant_version"),
        Index("ix_menu_studio_version_tenant", "tenant_id"),
    )

    tenant_id: Mapped[str] = mapped_column(String(36), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, server_default="{}")
    note: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    #: Version number this one was restored from, when it is a restore.
    restored_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_users_user.id", ondelete="SET NULL"), nullable=True
    )


class MenuTemplate(Base):
    """A saved company menu (own); pack templates are read from the pack, not stored."""

    __tablename__ = "oe_menu_studio_template"
    __table_args__ = (Index("ix_menu_studio_template_tenant", "tenant_id"),)

    tenant_id: Mapped[str] = mapped_column(String(36), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, server_default="{}")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_users_user.id", ondelete="SET NULL"), nullable=True
    )
