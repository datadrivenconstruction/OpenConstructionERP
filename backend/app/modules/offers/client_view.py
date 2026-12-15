# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""What the client sees of a priced line: a whitelist, so cost-side fields can never leak into the proposal."""

from __future__ import annotations

from typing import Any

#: Fields a client-facing line may carry. Labour hours, crews, cost breakdowns and resource rows are
#: deliberately absent: the client buys a price per unit, not our build-up.
CLIENT_LINE_FIELDS: tuple[str, ...] = (
    "kind",
    "ordinal",
    "description",
    "level",
    "unit",
    "quantity",
    "unit_rate",
    "total",
    "role",
    "alternative_of",
    "by_others",
    "section",
    "tax_rate",
    "image_document_id",
)


def client_line(line: dict[str, Any]) -> dict[str, Any]:
    """The line reduced to the client-visible fields."""
    return {k: line[k] for k in CLIENT_LINE_FIELDS if k in line}
