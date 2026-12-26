# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Which purchase order a supplier invoice bills against.

The link has two spellings and every reader has to accept both.
``Invoice.purchase_order_id`` is the column. Before it existed,
``POST /procurement/{po_id}/create-invoice/`` recorded the same fact as
``metadata_["po_id"]``, and those rows keep only the stamp: production gains
the column on boot through the schema heal, which adds columns and never
backfills them. A reader that looked at the column alone would silently lose
every order-created invoice raised before the upgrade.
"""

from __future__ import annotations

import uuid
from decimal import Decimal


def invoice_po_link(purchase_order_id: object, metadata: object) -> uuid.UUID | None:
    """Return the purchase order an invoice is linked to, or ``None``.

    Args:
        purchase_order_id: The invoice's ``purchase_order_id`` column value.
        metadata: The invoice's ``metadata_`` JSON, read for the legacy
            ``po_id`` stamp when the column is empty.

    Returns:
        The linked order id; the column wins when both are present.
    """
    for raw in (purchase_order_id, metadata.get("po_id") if isinstance(metadata, dict) else None):
        if raw is None or raw == "":
            continue
        if isinstance(raw, uuid.UUID):
            return raw
        try:
            return uuid.UUID(str(raw))
        except (ValueError, TypeError):
            continue
    return None


#: UNTDID 1001 document codes that lower what a supplier is owed (BT-3 of an e-invoice).
_CREDIT_CODES = frozenset({"381", "81", "83", "261", "262", "296", "308", "396", "420", "458", "532"})


def is_credit_note(metadata: object) -> bool:
    """Whether a stored invoice is a credit note, read where the e-invoice engine keeps the document type."""
    if not isinstance(metadata, dict):
        return False
    block = metadata.get("einvoice")
    block = block if isinstance(block, dict) else {}
    if str(block.get("type_code") or "").strip() in _CREDIT_CODES:
        return True
    return any(source.get(key) is True for source in (block, metadata) for key in ("credit_note", "is_credit_note"))


def signed_net(amount: object, metadata: object) -> Decimal:
    """An invoice's net as it moves its order: a credit note, stored with positive amounts, gives back."""
    try:
        net = Decimal(str(amount if amount not in (None, "") else "0"))
    except ArithmeticError:
        return Decimal("0")
    if not net.is_finite():
        return Decimal("0")
    return -abs(net) if is_credit_note(metadata) else net
