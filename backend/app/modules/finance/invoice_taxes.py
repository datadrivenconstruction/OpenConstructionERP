# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Several named sales taxes on an outgoing invoice.

``Invoice.tax_components`` is empty on an ordinary invoice, whose tax is the VAT of its lines and is
not touched here. With two or more entries every tax is charged on the subtotal and rounded on its
own, ``tax_amount`` is their sum, and the lines carry no VAT rate, because no single one is true.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from fastapi import HTTPException, status

from app.core import tax_components as taxes
from app.core.money import money_quantum


def _unprocessable(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=message)


def charge_invoice(
    components: Sequence[Mapping[str, Any]], *, subtotal: Decimal, currency: str | None
) -> tuple[list[dict[str, str]], Decimal]:
    """The taxes of an invoice with the amount of each, and their sum."""
    quantum = money_quantum(currency)
    charged = taxes.charge(subtotal, components, lambda amount: amount.quantize(quantum, rounding=ROUND_HALF_UP))
    return [{**c, "tax": format(c["tax"], "f")} for c in charged], sum((c["tax"] for c in charged), Decimal(0))


def checked_invoice_taxes(
    components: Sequence[Mapping[str, Any]],
    *,
    direction: str,
    subtotal: Decimal,
    currency: str | None,
    asserted_tax: Decimal | None,
) -> tuple[list[dict[str, str]], Decimal]:
    """The taxes to store, refused when the invoice cannot carry them or its tax figure disagrees.

    Raises:
        HTTPException: 422 for a supplier invoice, whose tax is what the supplier billed; 400 when
            the stated tax is not the sum of the separately rounded taxes.
    """
    if direction != "receivable":
        raise _unprocessable("Only an outgoing (receivable) invoice can list several sales taxes.")
    rows, total = charge_invoice(components, subtotal=subtotal, currency=currency)
    if asserted_tax is not None and asserted_tax != total:
        parts = " + ".join(f"{r['label']} {r['tax']}" for r in rows)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"tax_amount ({asserted_tax}) must equal the sum of the taxes ({parts} = {total}).",
        )
    return rows, total


def components_changed(old: Sequence[Mapping[str, Any]] | None, new: Sequence[Mapping[str, Any]] | None) -> bool:
    """Whether two lists charge different taxes, whatever the notation of their rates."""
    return taxes.normalise(old) != taxes.normalise(new)


def without_line_vat(items: Sequence[Any]) -> list[Any]:
    """Line inputs with their VAT cleared: the taxes are charged on the subtotal, not per line."""
    return [item.model_copy(update={"vat_rate": None, "vat_category": None}) for item in items]


def tax_rows(invoice: Any) -> list[tuple[str, str, Decimal]]:
    """``(label, rate, amount)`` per tax for printing; empty for an ordinary invoice."""
    components = getattr(invoice, "tax_components", None) or []
    if not taxes.is_multi(components):
        return []
    return [
        (str(c.get("label") or ""), str(c.get("rate") or ""), Decimal(str(c.get("tax") or "0"))) for c in components
    ]


def einvoice_block(invoice: Any) -> str | None:
    """Why this invoice cannot become an electronic invoice, ``None`` when nothing here stops it."""
    return taxes.einvoice_refusal(getattr(invoice, "tax_components", None))
