# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The sentences an exported bill prints when its total leaves an amount out."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from app.core.document_forms_i18n import load_document_forms


def sheet_note_labels(locale: str | None) -> dict[str, str]:
    """The PDF label table for a CSV or Excel file, English filling any key it lacks.

    Read from the files rather than from the PDF's own table: that one skips the
    languages no bundled font can draw, and a spreadsheet draws them itself.
    """
    code = (locale or "en").replace("_", "-").split("-")[0].strip().lower() or "en"
    labels: dict[str, str] = {}
    for language in ("en", code):
        strings = (load_document_forms(language).get("boq_pdf") or {}).get("strings") or {}
        labels.update({key: text for key, text in strings.items() if isinstance(text, str) and text})
    return labels


def left_out_notes(
    structured: Any,
    labels: Mapping[str, str],
    *,
    amount_text: Callable[[Any, str], str] | None = None,
) -> list[str]:
    """What the exported totals leave out, one sentence per currency, markup or list of lines.

    Args:
        structured: The export payload carrying the total flags.
        labels: Texts of the document language (``left_out_*``).
        amount_text: Writes an amount of a currency; the plain decimal when omitted.
    """
    notes = [
        labels["left_out_fx"].format(
            amount=amount_text(missing.amount, missing.currency) if amount_text else missing.amount,
            currency=missing.currency,
        )
        for missing in getattr(structured, "fx_missing", None) or ()
    ]
    if blended := getattr(structured, "blended_currencies", None):
        notes.append(labels["left_out_blended"].format(currencies=", ".join(blended)))
    notes += [
        labels["left_out_markup"].format(name=markup.name)
        for markup in getattr(structured, "unresolved_markups", None) or ()
    ]
    if unreadable := getattr(structured, "unreadable_lines", None):
        notes.append(labels["left_out_lines"].format(ordinals=", ".join(unreadable)))
    return notes
