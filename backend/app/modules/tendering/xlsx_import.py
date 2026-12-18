# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Read a priced bidder workbook back into a tender package's bid comparison.

The workbook the buyer sends (``render_bidder_xlsx``) carries the position id of
every line in a hidden column. A bidder fills in unit prices and notes and sends
it back; each line is matched to the package by that id, never by row number or
text, so a sorted, filtered or re-typed sheet still lands on the right lines.

A line is taken only when it names a position of the package, keeps its quantity
and carries a price it can read. Every other row is reported with its reason and
left out; the import is refused only when nothing at all can be taken. A bidder
may price the bill, not change it.
"""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import get_locale
from app.core.regional_format import parse_sheet_date
from app.core.validation.messages import translate
from app.modules.tendering.schemas import BidCreate, BidLineItem, XlsxImportPreview, XlsxRowCheck

logger = logging.getLogger(__name__)

MAX_XLSX_BYTES = 20 * 1024 * 1024

# The column layout of ``render_bidder_xlsx``; the table starts below a company header of varying height.
COL_ORDINAL, COL_QTY, COL_PRICE, COL_NOTE, COL_ID = 1, 4, 5, 7, 8
BIDDER_CELL = (1, 2)

#: Row issues that leave the row out of the bid.
EXCLUDING_ISSUES = frozenset(
    {"unknown_position", "missing_id", "quantity_changed", "duplicate_position", "invalid_price"}
)
FILE_ISSUES_BLOCKING = frozenset({"not_a_workbook", "no_bill", "nothing_priced"})

_THOUSANDTH = Decimal("0.001")


_LONE_THOUSANDS = re.compile(r"-?[1-9]\d{0,2},\d{3}")
_NUMBER_BODY = re.compile(r"-?[\d.,]*\d[\d.,]*")


def _decimal(value: object) -> Decimal | None:
    """Read a number a spreadsheet app wrote, as a number or as text.

    Text may carry a currency symbol or code, spaces (also no-break), apostrophes and either
    thousand style (``$1,234.50``, ``1.234,50``, ``1 234,5``); accounting negatives ``(5)`` read
    as negative. A lone comma is a decimal comma, except ``1,234`` (one to three digits, three after),
    which is read as thousands; several commas are thousands.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        out = Decimal(str(value))
        return out if out.is_finite() else None
    text = re.sub(r"[\s\u00a0\u202f'\u2019]", "", str(value))
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()")
    # Drop a leading and trailing symbol or code, keep what lies between.
    text = re.sub(r"^[^\d.,-]+|[^\d.,]+$", "", text)
    if not _NUMBER_BODY.fullmatch(text):
        return None
    if "," in text and "." in text:
        decimal_sep = "," if text.rfind(",") > text.rfind(".") else "."
        group_sep = "." if decimal_sep == "," else ","
        text = text.replace(group_sep, "").replace(decimal_sep, ".")
    elif text.count(",") > 1 or text.count(".") > 1 or _LONE_THOUSANDS.fullmatch(text):
        text = text.replace(",", "").replace(".", "")
    else:
        text = text.replace(",", ".")
    try:
        out = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    if not out.is_finite():
        return None
    return -out if negative else out


def _header_index(rows: list[tuple[Any, ...]]) -> int | None:
    """Index of the column-heading row: the first of the top rows whose eight columns all hold text."""
    for index, values in enumerate(rows[:60]):
        padded = list(values) + [None] * (COL_ID - len(values))
        if all(isinstance(v, str) and v.strip() for v in padded[:COL_ID]):
            return index
    return None


@dataclass
class SheetRow:
    """One data row read from the workbook."""

    row: int
    ordinal: str
    position_id: str
    quantity: Decimal | None
    price_raw: object
    note: str


@dataclass
class ParsedSheet:
    """The readable content of a bidder workbook."""

    bidder: str = ""
    bid_date: date | None = None
    rows: list[SheetRow] = field(default_factory=list)


def _sheet_grids(content: bytes) -> Iterator[list[tuple[Any, ...]]]:
    """The first ``COL_ID`` columns of each sheet of an xlsx, or of a csv export of one sheet.

    A web spreadsheet may add an empty sheet or save a csv, so the caller takes the first grid
    that holds the bill. Raises ``ValueError`` when the bytes are neither.
    """
    if content[:2] != b"PK":
        yield _csv_grid(content)
        return
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - any parser fault means "not a workbook we can read"
        raise ValueError("not_a_workbook") from exc
    try:
        for ws in wb.worksheets:
            yield list(ws.iter_rows(min_row=1, max_col=COL_ID, values_only=True))
    finally:
        wb.close()


def _csv_grid(content: bytes) -> list[tuple[Any, ...]]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("cp1252", errors="replace")
    if "\x00" in text or not text.strip():
        raise ValueError("not_a_workbook")
    first = text.splitlines()[0]
    delimiter = max(",;\t", key=first.count)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    return [tuple(cell if cell != "" else None for cell in row[:COL_ID]) for row in reader]


def parse_bidder_xlsx(content: bytes, country_code: str | None = None) -> ParsedSheet:
    """Read ids, quantities, prices, notes and the bid date; raises ``ValueError`` when it is no workbook."""
    cells: list[tuple[Any, ...]] = []
    header: int | None = None
    for cells in _sheet_grids(content):
        header = _header_index(cells)
        if header is not None:
            break
    if header is None:
        if content[:2] != b"PK":
            raise ValueError("not_a_workbook")  # text that is no bill is no csv export of one
        return ParsedSheet()
    # The company header above the table has no fixed height; the bidder's
    # name sits three rows above the column headings.
    name_row = cells[header - 3] if header >= 3 else ()
    bidder = str(name_row[BIDDER_CELL[1] - 1] or "").strip() if len(name_row) >= BIDDER_CELL[1] else ""
    parsed = ParsedSheet(bidder=bidder)
    date_row = cells[header - 1] if header >= 1 else ()
    if len(date_row) >= BIDDER_CELL[1]:
        parsed.bid_date = parse_sheet_date(date_row[BIDDER_CELL[1] - 1], country_code)
    for index, values in enumerate(cells[header + 1 :], start=header + 2):
        padded = list(values) + [None] * (COL_ID - len(values))
        pid = str(padded[COL_ID - 1] or "").strip()
        price = padded[COL_PRICE - 1]
        ordinal = str(padded[COL_ORDINAL - 1] or "").strip()
        if not pid and price in (None, "") and not ordinal:
            continue
        parsed.rows.append(
            SheetRow(
                row=index,
                ordinal=ordinal,
                position_id=pid,
                quantity=_decimal(padded[COL_QTY - 1]),
                price_raw=price,
                note=str(padded[COL_NOTE - 1] or "").strip(),
            )
        )
    return parsed


def check_rows(
    rows: list[SheetRow], priceable: dict[str, Any]
) -> tuple[list[XlsxRowCheck], dict[str, Decimal], dict[str, str], list[str]]:
    """Match rows to the bill by id.

    Returns:
        ``(checks, prices, notes, missing)``: one check per row, the accepted price and note
        per position id, and the ordinals of package lines the sheet does not price.
    """
    checks: list[XlsxRowCheck] = []
    prices: dict[str, Decimal] = {}
    notes: dict[str, str] = {}
    seen: set[str] = set()
    for row in rows:
        check = XlsxRowCheck(row=row.row, ordinal=row.ordinal, position_id=row.position_id or None)
        position = priceable.get(row.position_id) if row.position_id else None
        has_price = row.price_raw not in (None, "")
        if not row.position_id:
            # A text-only row without an id (a section heading) is not an error.
            if has_price:
                check.issues.append("missing_id")
            else:
                continue
        elif position is None:
            # A section heading is exported with its id but carries no price or quantity.
            if not has_price and row.quantity is None:
                continue
            check.issues.append("unknown_position")
        else:
            check.description = str(getattr(position, "description", "") or "")
            if row.position_id in seen:
                check.issues.append("duplicate_position")
            seen.add(row.position_id)
            bill_qty = _decimal(getattr(position, "quantity", None))
            if (
                row.quantity is not None
                and bill_qty is not None
                and row.quantity.quantize(_THOUSANDTH) != bill_qty.quantize(_THOUSANDTH)
            ):
                check.issues.append("quantity_changed")
            price = _decimal(row.price_raw) if has_price else None
            if has_price and (price is None or price < 0):
                check.issues.append("invalid_price")
            elif not has_price:
                check.issues.append("unpriced")
            elif not (set(check.issues) & EXCLUDING_ISSUES):
                prices[row.position_id] = price  # type: ignore[assignment]
                if row.note:
                    notes[row.position_id] = row.note
            check.unit_rate = format(price, "f") if price is not None else None
        checks.append(check)
    missing = [str(getattr(p, "ordinal", "") or pid) for pid, p in priceable.items() if pid not in seen]
    return checks, prices, notes, missing


def bidder_key(name: str) -> str:
    """A company name reduced to what tells two firms apart (case and spacing ignored)."""
    return " ".join(str(name or "").split()).casefold()


def previous_bid_of(bids: list[Any], company_name: str) -> Any | None:
    """The bid this bidder already has on the package, if any; the latest when several."""
    key = bidder_key(company_name)
    if not key:
        return None
    same = [b for b in bids if bidder_key(getattr(b, "company_name", "")) == key and b.status != "rejected"]
    if not same:
        return None
    return max(same, key=lambda b: (str(b.submitted_at or ""), str(getattr(b, "created_at", "") or "")))


class XlsxBidImportService:
    """Check a bidder workbook against a package and write it as a bid."""

    def __init__(self, session: AsyncSession) -> None:
        from app.modules.tendering.service import TenderingService
        from app.modules.tendering.x84_import import X84BidImportService

        self.session = session
        self.tendering = TenderingService(session)
        self._x84 = X84BidImportService(session)

    async def check(
        self, package_id: uuid.UUID, filename: str, content: bytes, *, company_name: str = ""
    ) -> tuple[XlsxImportPreview, Any, dict]:
        """Parse and match the file; nothing is stored.

        ``company_name`` (else the name the bidder wrote on the sheet) finds
        the bid of the same bidder the import would replace.
        """
        from app.modules.boq.gaeb_common import is_excluded_from_total

        if len(content) > MAX_XLSX_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, detail="file_too_large")
        package = await self.tendering.get_package(package_id)
        file_issues: list[str] = []
        try:
            from app.modules.projects.repository import ProjectRepository

            project = await ProjectRepository(self.tendering.session).get_by_id(package.project_id)
            sheet = parse_bidder_xlsx(content, getattr(project, "country_code", None))
        except ValueError:
            sheet = ParsedSheet()
            file_issues.append("not_a_workbook")
        _, currency = await self.tendering._project_name_and_currency(package)  # noqa: SLF001
        if not currency:
            meta_currency = (package.metadata_ or {}).get("currency")
            currency = meta_currency.strip().upper() if isinstance(meta_currency, str) else ""
        priceable = await self._x84._priceable(package)  # noqa: SLF001 - the same scope the portal and X84 read
        checks, prices, notes, missing = check_rows(sheet.rows, priceable)
        if not priceable:
            file_issues.append("no_bill")
        if not prices and "not_a_workbook" not in file_issues:
            file_issues.append("nothing_priced")
        total = sum(
            (
                prices[pid] * (_decimal(priceable[pid].quantity) or Decimal("0"))
                for pid in prices
                if not is_excluded_from_total(priceable[pid])
            ),
            Decimal("0"),
        )
        unmatched = [c for c in checks if set(c.issues) & {"unknown_position", "missing_id"}]
        preview = XlsxImportPreview(
            filename=filename,
            sha256=hashlib.sha256(content).hexdigest(),
            bidder=sheet.bidder,
            currency=currency,
            file_issues=file_issues,
            rows=checks,
            matched=sum(1 for c in checks if c.position_id and "unknown_position" not in c.issues),
            priced=len(prices),
            unmatched=unmatched,
            missing_ordinals=missing,
            total_amount=format(total.quantize(Decimal("0.01")), "f"),
            blocking=bool(set(file_issues) & FILE_ISSUES_BLOCKING),
        )
        previous = previous_bid_of(
            await self.tendering.repo.list_bids_for_package(package.id), company_name or sheet.bidder
        )
        if previous is not None:
            preview.replaces_bid_id = str(previous.id)
            preview.replaces_submitted_at = previous.submitted_at or (
                previous.created_at.isoformat() if getattr(previous, "created_at", None) else None
            )
        return preview, package, {"prices": prices, "notes": notes, "priceable": priceable, "currency": currency}

    async def import_bid(
        self,
        package_id: uuid.UUID,
        filename: str,
        content: bytes,
        *,
        company_name: str,
        contact_email: str = "",
    ) -> Any:
        """Write the priced lines as a submitted bid; refused while the file cannot be taken at all.

        A bidder who already has a bid on the package gets it replaced: the
        same bid takes the new prices, and what it said before is kept in its
        metadata, so the comparison never counts the bidder twice.
        """
        preview, package, ctx = await self.check(package_id, filename, content, company_name=company_name)
        if preview.blocking:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="xlsx_has_blocking_issues")
        prices: dict[str, Decimal] = ctx["prices"]
        priceable: dict[str, Any] = ctx["priceable"]
        items: list[BidLineItem] = []
        for pid, position in priceable.items():
            if pid not in prices:
                continue
            quantity = _decimal(position.quantity) or Decimal("0")
            items.append(
                BidLineItem(
                    position_id=pid,
                    description=position.description or "",
                    unit=position.unit or "",
                    quantity=float(quantity),
                    unit_rate=prices[pid],
                    total=float(prices[pid] * quantity),
                )
            )
        unpriced = [pid for pid in priceable if pid not in prices]
        metadata = {
            "source": "excel",
            "file_name": filename[:255],
            "file_sha256": preview.sha256,
            "unpriced_position_ids": unpriced,
            "unpriced_count": len(unpriced),
            "unmatched_rows": [c.row for c in preview.unmatched][:200],
            "line_notes": notes_for_metadata(ctx["notes"]),
        }
        if preview.replaces_bid_id:
            return await self._replace(
                uuid.UUID(preview.replaces_bid_id), items, preview, ctx["currency"], contact_email, metadata
            )
        return await self.tendering.create_bid(
            package.id,
            BidCreate(
                company_name=company_name,
                contact_email=contact_email,
                total_amount=preview.total_amount,
                currency=ctx["currency"],
                status="submitted",
                line_items=items,
                metadata=metadata,
            ),
        )

    async def _replace(
        self,
        bid_id: uuid.UUID,
        items: list[BidLineItem],
        preview: XlsxImportPreview,
        currency: str,
        contact_email: str,
        metadata: dict[str, Any],
    ) -> Any:
        """Put a re-imported workbook's prices on the bidder's existing bid."""
        from datetime import UTC, datetime

        from app.modules.tendering.service import _BID_FIGURES_FROZEN_STATES

        bid = await self.tendering.get_bid(bid_id)
        package = await self.tendering.get_package(bid.package_id)
        if package.status in _BID_FIGURES_FROZEN_STATES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=translate("errors.tender_package_closed", locale=get_locale(), status=package.status),
            )
        old_meta = dict(bid.metadata_ or {})
        history = list(old_meta.get("replaced_versions") or [])[-19:]
        history.append(
            {
                "submitted_at": bid.submitted_at,
                "total_amount": str(bid.total_amount or ""),
                "file_name": old_meta.get("file_name", ""),
                "file_sha256": old_meta.get("file_sha256", ""),
            }
        )
        bid.line_items = [item.model_dump(mode="json") for item in items]
        bid.total_amount = preview.total_amount
        bid.currency = currency or bid.currency
        bid.status = "submitted"
        bid.submitted_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        if contact_email:
            bid.contact_email = contact_email
        bid.metadata_ = {**old_meta, **metadata, "replaced_versions": history}
        await self.session.flush()
        await self.session.refresh(bid)
        await self.tendering.advance_status(package.id, "collecting")
        logger.info("Bid %s replaced by a re-imported workbook", bid_id)
        return bid


def notes_for_metadata(notes: dict[str, str]) -> dict[str, str]:
    """Bidder notes per position, cut to what fits a bid's metadata."""
    return {pid: text[:500] for pid, text in list(notes.items())[:2000]}
