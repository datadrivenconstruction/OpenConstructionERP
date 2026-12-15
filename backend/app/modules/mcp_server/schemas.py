# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Request and response schemas of the MCP server module's REST surface."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class DraftResponse(BaseModel):
    """One AI draft as the review page shows it."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    kind: str
    status: str
    title: str
    payload: dict[str, Any] = Field(default_factory=dict)
    confidence: str
    rationale: str = ""
    client_name: str = ""
    created_by: UUID
    reviewed_by: UUID | None = None
    result_id: str = ""
    created_at: datetime | None = None


class DraftListResponse(BaseModel):
    """A page of drafts."""

    items: list[DraftResponse]
    total: int
    offset: int
    limit: int


class DraftAccept(BaseModel):
    """Optional edits the reviewer makes before accepting."""

    payload: dict[str, Any] | None = Field(
        default=None, description="Replacement fields for the suggested record, e.g. a corrected quantity."
    )


class ToolInfo(BaseModel):
    """One tool, for the settings page and the server card."""

    name: str
    title: str
    read_only: bool
    description: str


class ServerStatus(BaseModel):
    """What an administrator needs to connect a client."""

    enabled: bool
    endpoint: str
    transport: str = "streamable-http"
    auth: list[str]
    protocol_version: str
    tools: list[ToolInfo]
    resources: list[str]
    prompts: list[str]
