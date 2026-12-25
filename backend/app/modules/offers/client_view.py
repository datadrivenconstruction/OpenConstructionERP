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


# Lines the estimate basis drafts for the estimator: markups, contingency, preliminaries, price
# provenance and gaps in the bill. They tell the client how the price was made, so they stay in house.
_INTERNAL_BASES = frozenset({"markup", "allowance", "preliminaries", "provenance", "flag"})


def client_basis_texts(items: list[dict[str, Any]] | None) -> list[str]:
    """Enabled estimate basis lines a client may read; a line a person added is always one of them."""
    return [
        str(i["text"])
        for i in items or []
        if i.get("enabled", True)
        and i.get("text")
        and (i.get("source") == "manual" or i.get("id") == "asm-provisional" or i.get("basis") not in _INTERNAL_BASES)
    ]
