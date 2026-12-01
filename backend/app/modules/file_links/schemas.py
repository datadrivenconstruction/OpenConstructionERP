# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Signed file link request and response schemas."""

from __future__ import annotations

from pydantic import BaseModel, Field


class RevokeRequest(BaseModel):
    """Which file's links to kill."""

    file_kind: str = Field(min_length=1, max_length=50)
    file_id: str = Field(min_length=1, max_length=255)


class RevokeResponse(BaseModel):
    """Echo of the revoked file."""

    file_kind: str
    file_id: str
    revoked: bool
