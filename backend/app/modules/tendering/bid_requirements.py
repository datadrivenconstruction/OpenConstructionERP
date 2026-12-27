# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""What a firm must have uploaded before its bid counts as complete.

* A lump sum is backed by the firm's own offer PDF, because no line prices explain it.
* An insurance certificate is asked for when the package says so. New packages do;
  the buyer switches it off per package. A package stored without the setting asks
  for none, so a tender that is already out keeps the terms it went out with.

One offer PDF and one insurance certificate stand per firm; everything else is an attachment.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.tendering.models import TenderBidFile

#: Package metadata key of the per-package setting.
INSURANCE_REQUIRED_KEY = "insurance_required"
OFFER_PDF = "offer_pdf"
INSURANCE = "insurance"
#: Kinds of which one file per firm stands; a new upload replaces the old one.
SINGLE_FILE_KINDS = frozenset({OFFER_PDF, INSURANCE})
#: A file of an earlier submission the firm has since replaced or removed. The buyer keeps it.
SUPERSEDED = "superseded"


def insurance_required(metadata: Mapping[str, Any] | None) -> bool:
    """Whether bidders of this package must send an insurance certificate."""
    return (metadata or {}).get(INSURANCE_REQUIRED_KEY) is True


def with_defaults(metadata: Mapping[str, Any] | None) -> dict[str, Any]:
    """Metadata of a new package: an insurance certificate is asked for unless the buyer said otherwise."""
    return {INSURANCE_REQUIRED_KEY: True, **(metadata or {})}


def missing_files(*, pricing_mode: str, needs_insurance: bool, kinds: set[str]) -> list[str]:
    """The file kinds still missing before the bid may be submitted, offer first."""
    missing = []
    if pricing_mode == "lump_sum" and OFFER_PDF not in kinds:
        missing.append(OFFER_PDF)
    if needs_insurance and INSURANCE not in kinds:
        missing.append(INSURANCE)
    return missing


async def require_files(
    session: AsyncSession, *, package_id: uuid.UUID, recipient_id: str, metadata: Mapping[str, Any], pricing_mode: str
) -> None:
    """Refuse an incomplete submission.

    Raises:
        HTTPException 422: ``{"code": "bid_files_missing", "missing": [...]}``.
    """
    rows = await session.execute(
        select(TenderBidFile.kind)
        .where(TenderBidFile.package_id == package_id, TenderBidFile.recipient_id == recipient_id)
        .distinct()
    )
    missing = missing_files(
        pricing_mode=pricing_mode,
        needs_insurance=insurance_required(metadata),
        kinds=set(rows.scalars().all()),
    )
    if missing:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "bid_files_missing", "missing": missing},
        )
