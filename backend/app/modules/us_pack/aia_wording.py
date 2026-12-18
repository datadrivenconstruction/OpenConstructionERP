# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Words the payment application prints, shared by its PDF and its workbook.

Written for this platform. The published payment forms are copyrighted, so
neither their certification text nor their artwork is reproduced here; only the
line numbering that contracts refer to is the same.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

TITLE = "Application and Certificate for Payment"
NOTICE = "Numbered in G702/G703 line order. This is not a published AIA form."

CONTRACTOR_STATEMENT = (
    "The contractor confirms that this application shows the work in place and the materials stored at the end "
    "of the period above, valued at contract prices; that subcontractors and suppliers have received their share "
    "of earlier payments; and asks for payment of line 8."
)
CERTIFIER_STATEMENT = (
    "The certifier has checked this application against the progress on site and the records supplied, and "
    "recommends payment of the amount certified. Signing changes no right or duty under the contract."
)

SIGNATURE_LINES: tuple[str, ...] = ("Signature", "Name and title", "Date")
NOTARY_LINES: tuple[str, ...] = (
    "State / County",
    "Sworn before me on",
    "Notary public",
    "Commission expires",
)

#: Rows of the change order summary every application prints, key and label.
CHANGE_ROWS: tuple[tuple[str, str], ...] = (
    ("previous", "Approved in previous periods"),
    ("this_period", "Approved this period"),
    ("later", "Approved after the period end"),
    ("undated", "Without an approval date on record"),
)


def change_rows(app: dict[str, Any]) -> list[tuple[str, Decimal, Decimal]]:
    """The change order summary as (label, additions, deductions)."""
    data = app.get("change_order_summary") or {}

    def amount(bucket: str, side: str) -> Decimal:
        return Decimal(str((data.get(bucket) or {}).get(side) or 0))

    return [(label, amount(key, "additions"), amount(key, "deductions")) for key, label in CHANGE_ROWS]
