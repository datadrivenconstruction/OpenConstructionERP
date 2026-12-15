# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""MCP server ORM model.

Tables:
    oe_mcp_server_draft - a suggestion an AI agent left through the MCP server
    (a bill of quantities line, a request for information, a note). It is
    never a record of the module it is meant for until a person accepts it;
    accepting creates that record through the module's own REST endpoint with
    the reviewer's credentials, so the reviewer's permissions decide.
"""

import uuid

from sqlalchemy import JSON, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import GUID, Base


class McpDraft(Base):
    """A pending AI suggestion awaiting a person's decision."""

    __tablename__ = "oe_mcp_server_draft"

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_projects_project.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # boq_position | rfi | note
    kind: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    # pending | accepted | rejected
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", server_default="pending")
    title: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    # The suggested record, in the shape the target module's create endpoint takes.
    payload: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        JSON, nullable=False, default=dict, server_default="{}"
    )
    # Decimal string 0..1, as stated by the agent; never computed here.
    confidence: Mapped[str] = mapped_column(String(10), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    # Name the MCP client reported in its initialize handshake, for provenance.
    client_name: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    created_by: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    # Id of the record created on accept (position, RFI), empty otherwise.
    result_id: Mapped[str] = mapped_column(String(36), nullable=False, default="", server_default="")
