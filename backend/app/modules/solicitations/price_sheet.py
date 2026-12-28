# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""An offer's priced spreadsheet, read with the bill importer's column and number recognition.

The bill importer turns an empty price into zero because a bill needs a figure. An offer does not:
an empty or unreadable cell stays empty here, which means unknown or not published.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

from app.core.outsider_uploads import PARTNER_UPLOADS
from app.core.upload_guards import reject_if_xlsx_bomb
from app.modules.boq.importers._encoding import parse_numeric_cell
from app.modules.boq.importers.excel import (
    _grouping_conventions,
    _parse_csv,
    _parse_rows_from_excel,
    partition_summary_rows,
)
from app.modules.solicitations.schemas import OfferLineCreate, SheetNote

#: Spreadsheets only; the size is capped by the administrator's limit for estimates before this policy.
PRICE_SHEETS = replace(PARTNER_UPLOADS, extensions=frozenset({".xlsx", ".xls", ".csv"}), max_bytes=100 * 1024 * 1024)
MAX_LINES = 20_000
_STEP = Decimal("0.0001")
_LIMIT = Decimal(10) ** 14
#: Importer column -> offer line field.
_FIGURES = {"quantity": "quantity", "unit_rate": "unit_price", "total": "amount"}
_TEXTS = {"ordinal": ("item_code", 60), "unit": ("unit", 20)}


@dataclass
class PriceSheet:
    lines: list[OfferLineCreate] = field(default_factory=list)
    notes: list[SheetNote] = field(default_factory=list)


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def read_price_sheet(content: bytes, extension: str) -> PriceSheet:
    """The items of a priced spreadsheet, and a note for every cell or row not taken over.

    Raises:
        ValueError: The file is damaged, names no description column, or holds too many rows.
    """
    if extension == ".xlsx":
        reject_if_xlsx_bomb(content)
    try:
        if extension == ".csv":
            rows, meta = _parse_csv(content)
        else:
            rows, meta = _parse_rows_from_excel(content)
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001 - the spreadsheet readers raise their own mix for a damaged file
        raise ValueError("unreadable spreadsheet") from exc
    if len(rows) > MAX_LINES or (rows and not any(_text(row.get("description")) for row in rows)):
        raise ValueError("no description column, or too many rows")

    sheet = PriceSheet()
    dots, commas = _grouping_conventions(rows, meta.get("header_language"))
    kept, summary = partition_summary_rows(
        rows, row_numbers=meta.get("row_numbers"), dot_thousands=dots, comma_thousands=commas
    )
    for report in summary:
        sheet.notes.append(
            SheetNote(
                code="summary_row", row=report["row"], sheet=report.get("sheet", ""), text=report["description"][:120]
            )
        )
    if rows and not any(row.get(column) is not None for row in rows for column in ("unit_rate", "total")):
        sheet.notes.append(SheetNote(code="column_missing", column="unit_price"))

    for number, row in kept:
        description = _text(row.get("description"))
        figures: dict[str, Decimal | None] = {}
        written = False

        def note(code: str, column: str, text: str, *, number: int = number, row: dict[str, Any] = row) -> None:
            sheet.notes.append(
                SheetNote(code=code, row=number, sheet=_text(row.get("_sheet")), column=column, text=text[:120])
            )

        for column, name in _FIGURES.items():
            raw = row.get(column)
            if not _text(raw):
                continue
            written = True
            parsed, error = parse_numeric_cell(raw, dot_thousands=dots, comma_thousands=commas)
            value = None if error or parsed is None else Decimal(repr(parsed))
            if value is None or abs(value) >= _LIMIT:
                note("not_a_number", name, _text(raw))
            elif value < 0:
                note("negative", name, _text(raw))
            else:
                figures[name] = value.quantize(_STEP)
        texts: dict[str, str] = {}
        for column, (name, limit) in _TEXTS.items():
            texts[name] = _text(row.get(column))
            if len(texts[name]) > limit:
                note("too_long", name, texts[name])
                texts[name] = texts[name][:limit]
        # A heading names a group of work and carries neither a unit nor a figure.
        if not written and not texts["unit"]:
            continue
        if not description and not texts["item_code"]:
            continue
        sheet.lines.append(OfferLineCreate(description=description, **texts, **figures))
    return sheet
