# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issues register ORM models.

The register owns no issue rows: every issue lives in its source module
(punch list, NCR, RFI, ...). It owns only what spans sources.

Tables:
    oe_issues_saved_view     - a named filter set over the unified register.
    oe_issues_guest_response - a reply an external guest left on one issue
                               through an issue-set share link. Kept here,
                               never written into the source record, so an
                               unauthenticated caller can not change an RFI's
                               official answer or a punch item's status.
"""

from __future__ import annotations

import uuid

from sqlalchemy import JSON, Boolean, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import GUID, Base


class IssueSavedView(Base):
    """A named, reusable filter set over the unified issues register."""

    __tablename__ = "oe_issues_saved_view"
    __table_args__ = (Index("ix_issues_saved_view_project_owner", "project_id", "owner_id"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_users_user.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    #: The filter set, the same keys the list endpoint takes as query parameters.
    filters: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")  # type: ignore[assignment]
    sort: Mapped[str] = mapped_column(String(16), nullable=False, default="priority", server_default="priority")
    #: Visible to every project member, not only its owner.
    is_shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")


class IssueGuestResponse(Base):
    """A guest's reply on one issue, recorded with the guest's stated identity."""

    __tablename__ = "oe_issues_guest_response"
    __table_args__ = (Index("ix_issues_guest_response_issue", "project_id", "source", "source_id"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False
    )
    share_link_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_documents_share_link.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source: Mapped[str] = mapped_column(String(24), nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    #: ``comment`` (permission comment) or ``response`` (permission respond).
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="comment")
    guest_name: Mapped[str] = mapped_column(String(255), nullable=False)
    guest_email: Mapped[str] = mapped_column(String(255), nullable=False)
    guest_company: Mapped[str | None] = mapped_column(String(255), nullable=True, default=None)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    #: Internal follow-up: a team member marks the response as read.
    acknowledged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
