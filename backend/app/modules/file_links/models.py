# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Signed file link ORM models.

Tables:
    oe_file_links_nonce - the current revocation nonce of one file; rotating it kills
                          every link minted before
    oe_file_links_use   - one row per redeemed one-time link (``jti`` unique)
"""

from datetime import datetime

from sqlalchemy import DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class FileLinkNonce(Base):
    """Per-file nonce; a file without a row has the empty nonce."""

    __tablename__ = "oe_file_links_nonce"
    __table_args__ = (UniqueConstraint("file_kind", "file_id", name="uq_file_links_nonce_file"),)

    file_kind: Mapped[str] = mapped_column(String(50), nullable=False)
    file_id: Mapped[str] = mapped_column(String(255), nullable=False)
    nonce: Mapped[str] = mapped_column(String(64), nullable=False)
    rotated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)


class FileLinkUse(Base):
    """A one-time link that has been redeemed; the unique ``jti`` makes a second use fail."""

    __tablename__ = "oe_file_links_use"

    jti: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    file_kind: Mapped[str] = mapped_column(String(50), nullable=False)
    file_id: Mapped[str] = mapped_column(String(255), nullable=False)
    audience: Mapped[str] = mapped_column(String(32), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
