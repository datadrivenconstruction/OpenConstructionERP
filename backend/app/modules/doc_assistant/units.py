# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Cut a document into citable units: paragraphs and table cells, each with an exact locator.

The project assistant ranks 140-word windows; the document agent needs something a reader can
find on paper, so every unit here is a whole paragraph (or one table cell) addressed as
``page / paragraph`` or ``page / table / row / column``. Paragraph numbering restarts on every
page and counts only text paragraphs, the way a person counts down a printed page.

Extracted PDF text has no blank lines between paragraphs, so a paragraph also starts at a clause
number (``14.7``, ``(b)``, ``Clause 3``), at a heading, or after a line that ends a sentence and
falls well short of the page's usual line length. A run of two or more lines split into the same
number of columns (tabs, pipes or wide gaps) is a table; its first row is kept as the header so a
cell can be quoted with its column name.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from statistics import median
from typing import Any

from app.modules.doc_assistant.core import PAGE_BREAK, Passage

_CLAUSE_RE = re.compile(
    r"^\s*(?:(?:clause|article|section|§)\s*)?(\d{1,3}(?:\.\d{1,3}){0,4}\.?|\([a-z]{1,3}\)|\([ivx]{1,5}\)|[a-z]\))\s+\S",
    re.IGNORECASE,
)
_CLAUSE_NO_RE = re.compile(r"^\s*(?:(?:clause|article|section|§)\s*)?(\d{1,3}(?:\.\d{1,3}){0,4})\b", re.IGNORECASE)
_CELL_SPLIT = re.compile(r"\t+|\s*\|\s*|\s{3,}")
_SENTENCE_END = re.compile(r"[.;:!?)\]]\s*$")
MAX_UNIT_CHARS = 4000


@dataclass(slots=True)
class Unit:
    """One citable piece of a document."""

    kind: str  # paragraph | cell
    page: int | None
    text: str
    paragraph: int | None = None
    clause: str | None = None
    table: int | None = None
    row: int | None = None
    col: int | None = None
    column: str | None = None  # header text of the cell's column
    field_name: str | None = None  # for records without pages (an RFI's question or response)
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def locator(self) -> dict[str, Any]:
        loc: dict[str, Any] = {"kind": self.kind}
        for key in ("page", "paragraph", "clause", "table", "row", "col", "column", "field_name"):
            val = getattr(self, key)
            if val is not None:
                loc["field" if key == "field_name" else key] = val
        return loc

    @property
    def label(self) -> str:
        where = []
        if self.field_name:
            where.append(self.field_name)
        if self.page is not None:
            where.append(f"p. {self.page}")
        if self.kind == "cell":
            where.append(
                f"table {self.table}, row {self.row}, col {self.col}" + (f" ({self.column})" if self.column else "")
            )
        elif self.paragraph is not None:
            where.append(f"¶ {self.paragraph}")
        if self.clause:
            where.append(f"cl. {self.clause}")
        return ", ".join(where)

    def key(self) -> str:
        if self.kind == "cell":
            return f"{self.field_name or ''}p{self.page}t{self.table}r{self.row}c{self.col}"
        return f"{self.field_name or ''}p{self.page}¶{self.paragraph}"


def _cells(line: str) -> list[str]:
    parts = [p.strip() for p in _CELL_SPLIT.split(line.strip())]
    return [p for p in parts if p]


def _is_table_line(line: str) -> bool:
    return len(_cells(line)) >= 2 and ("\t" in line or "|" in line or re.search(r"\S\s{3,}\S", line) is not None)


def _starts_paragraph(line: str) -> bool:
    if _CLAUSE_RE.match(line):
        return True
    stripped = line.strip()
    # A short line in capitals is a heading.
    return 0 < len(stripped) <= 80 and stripped.upper() == stripped and any(c.isalpha() for c in stripped)


def _page_units(page_no: int | None, text: str, field_name: str | None = None) -> list[Unit]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    widths = [len(ln.strip()) for ln in lines if len(ln.strip()) > 20]
    typical = median(widths) if widths else 80
    units: list[Unit] = []
    para: list[str] = []
    table_rows: list[list[str]] = []
    para_no = 0
    table_no = 0

    def flush_para() -> None:
        nonlocal para_no
        body = " ".join(s.strip() for s in para if s.strip())
        para.clear()
        if not body:
            return
        para_no += 1
        m = _CLAUSE_NO_RE.match(body)
        units.append(
            Unit(
                kind="paragraph",
                page=page_no,
                paragraph=para_no,
                clause=m.group(1) if m else None,
                text=body[:MAX_UNIT_CHARS],
                field_name=field_name,
            )
        )

    def flush_table() -> None:
        nonlocal table_no
        rows = list(table_rows)
        table_rows.clear()
        if len(rows) < 2:
            for r in rows:  # a single split line is ordinary text
                para.append("  ".join(r))
            return
        flush_para()
        table_no += 1
        header = rows[0]
        for r_idx, row in enumerate(rows, start=1):
            for c_idx, cell in enumerate(row, start=1):
                units.append(
                    Unit(
                        kind="cell",
                        page=page_no,
                        table=table_no,
                        row=r_idx,
                        col=c_idx,
                        column=header[c_idx - 1] if r_idx > 1 and c_idx <= len(header) else None,
                        text=cell[:MAX_UNIT_CHARS],
                        field_name=field_name,
                        meta={"row_text": " | ".join(row)[:600]},
                    )
                )

    prev = ""
    for line in lines:
        stripped = line.strip()
        if _is_table_line(line):
            table_rows.append(_cells(line))
            prev = ""
            continue
        if table_rows:
            flush_table()
        if not stripped:
            flush_para()
            prev = ""
            continue
        ended = bool(_SENTENCE_END.search(prev)) and len(prev) < 0.8 * typical
        if para and (_starts_paragraph(line) or ended):
            flush_para()
        para.append(stripped)
        prev = stripped
    if table_rows:
        flush_table()
    flush_para()
    return units


def document_units(content_text: str) -> list[Unit]:
    """Units of an extracted document; pages are separated by form feeds."""
    out: list[Unit] = []
    for page_no, page_text in enumerate((content_text or "").split(PAGE_BREAK), start=1):
        if page_text.strip():
            out += _page_units(page_no, page_text)
    return out


def record_units(fields: list[tuple[str, str]]) -> list[Unit]:
    """Units of a record without pages (an RFI): addressed by field and paragraph."""
    out: list[Unit] = []
    for name, text in fields:
        if text and text.strip():
            out += _page_units(None, text, field_name=name)
    return out


def as_passages(units: list[Unit], *, source_kind: str, source_id: str, title: str, link: str) -> list[Passage]:
    """Wrap units as passages so the assistant's ranking and claim checks apply unchanged."""
    out = []
    for u in units:
        text = (
            u.text
            if u.kind == "paragraph"
            else f"{u.column + ': ' if u.column else ''}{u.text} ({u.meta.get('row_text', '')})"
        )
        out.append(
            Passage(
                passage_id=f"{source_id}:{u.key()}",
                source_kind=source_kind,
                source_id=source_id,
                title=title,
                text=text,
                document_id=source_id if source_kind != "rfi" else None,
                page=u.page,
                section=f"cl. {u.clause}" if u.clause else None,
                deep_link=f"{link}#page={u.page}" if u.page and link else link,
                meta={"unit": u},
            )
        )
    return out
