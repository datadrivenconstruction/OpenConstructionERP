# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Agent rule ORM models.

* ``oe_agent_rules_rule`` - the live rule: who owns it, which project, its current definition.
* ``oe_agent_rules_version`` - every saved definition, immutable; a run names the version it used.
* ``oe_agent_rules_run`` - one evaluation (live, dry run or manual) with its matches and proposals.

The proposals themselves are rows of ``oe_erp_chat_action`` with ``source="rule"`` and the run id as
``batch_id``, so preview, apply, reject, undo and audit are the ones every other proposal uses.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import GUID, Base


class AgentRule(Base):
    """A user's rule on one project. ``definition`` mirrors the latest version row."""

    __tablename__ = "oe_agent_rules_rule"

    owner_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_users_user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    template_key: Mapped[str | None] = mapped_column(String(48), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    # {"trigger": {...}, "source": "...", "match": "all"|"any", "conditions": [...], "actions": [...]}
    definition: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)  # type: ignore[type-arg]
    trigger_type: Mapped[str] = mapped_column(String(16), nullable=False, default="manual", index=True)
    trigger_event: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return f"<AgentRule {self.name!r} v{self.version}>"


class AgentRuleVersion(Base):
    """One saved definition of a rule; never updated after insert."""

    __tablename__ = "oe_agent_rules_version"
    __table_args__ = (UniqueConstraint("rule_id", "version", name="uq_agent_rules_version"),)

    rule_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_agent_rules_rule.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    definition: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)  # type: ignore[type-arg]
    saved_by: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    note: Mapped[str] = mapped_column(String(255), nullable=False, default="")


class AgentRuleRun(Base):
    """One evaluation of a rule."""

    __tablename__ = "oe_agent_rules_run"

    rule_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_agent_rules_rule.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    mode: Mapped[str] = mapped_column(String(12), nullable=False)  # live | dry_run
    trigger: Mapped[str] = mapped_column(
        String(80), nullable=False, default="manual"
    )  # manual | schedule | event:<name>
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ok")  # ok | refused | failed | rolled_back
    started_by: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    window_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    scanned: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    matched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    proposed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Per match: entity, the values the conditions saw, and the would-be or real proposals.
    results: Mapped[list] = mapped_column(JSON, nullable=False, default=list)  # type: ignore[type-arg]
    error: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # type: ignore[type-arg]
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
