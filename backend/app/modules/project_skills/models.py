# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project skills ORM models.

Tables:
    oe_project_skills_skill    - one rule of a project: a structured rule, the
                                 instructions people and agents read, and worked
                                 examples. ``version`` grows with every edit.
    oe_project_skills_version  - append-only snapshot of a skill at each version,
                                 so an agent draft can say which rule it applied.
"""

from __future__ import annotations

import uuid

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import GUID, Base

SKILL_KINDS = (
    "naming",
    "sheet_set",
    "status_codes",
    "approval_stages",
    "procedure",
    "house_style",
    "norms",
    "custom",
)


class ProjectSkill(Base):
    """A project rule: structured ``rule`` + ``instructions`` text + ``examples``."""

    __tablename__ = "oe_project_skills_skill"
    __table_args__ = (UniqueConstraint("project_id", "key", name="uq_project_skills_skill_key"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Stable slug inside the project (``naming``, ``suitability_codes``, ...); templates reuse it.
    key: Mapped[str] = mapped_column(String(80), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False, default="custom", index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    rule: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)  # type: ignore[type-arg]
    instructions: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # [{"value": str, "valid": bool, "note": str}]
    examples: Mapped[list] = mapped_column(JSON, nullable=False, default=list)  # type: ignore[type-arg]
    tags: Mapped[list] = mapped_column(JSON, nullable=False, default=list)  # type: ignore[type-arg]
    # Higher first when the context budget is tight (0-100).
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # Preset the skill was seeded from (``iso19650``, ``DE``, ...) or ``custom``.
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="custom")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)

    def __repr__(self) -> str:
        return f"<ProjectSkill {self.key} v{self.version} project={self.project_id}>"


class ProjectSkillVersion(Base):
    """Snapshot of a skill as it stood at ``version``."""

    __tablename__ = "oe_project_skills_version"
    __table_args__ = (UniqueConstraint("skill_id", "version", name="uq_project_skills_version"),)

    skill_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_project_skills_skill.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)  # type: ignore[type-arg]
    changed_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    change_note: Mapped[str] = mapped_column(String(500), nullable=False, default="")
