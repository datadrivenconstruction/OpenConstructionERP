# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Word (DOCX) output of the document generator, beside the PDF one.

It takes the same structured layout as :func:`app.core.doc_templates.pdf.render_document_pdf`
(blocks, merge values, meta rows, item table, totals, legal notes, signature) and
writes a ``.docx`` the recipient can edit. With a firm's own ``.docx`` template the
template is the page: its styles, fonts, headers, footers and logo stay as they
are and the generator only fills placeholders:

* ``{{path}}`` anywhere (body, table cells, headers, footers) - a merge value;
* ``{{block.<name>}}`` alone in a paragraph - that block's paragraphs, in the
  placeholder paragraph's style;
* ``{{meta}}``, ``{{items}}``, ``{{totals}}``, ``{{legal}}`` alone in a paragraph -
  the meta rows, the item table, the totals and the locked legal notes;
* a table row holding ``{{item.<key>}}`` or ``{{item.col<N>}}`` - repeated once per
  item row (the row's formatting is kept).

A template without any structural placeholder is treated as a letterhead: the
whole generated content is appended after it. Word splits typed text into runs
at will, so placeholders are found per paragraph, not per run.

Values are inserted as plain text after the block markup is parsed, so a merge
value can never become formatting. python-docx is imported lazily.
"""

from __future__ import annotations

import copy
import io
import logging
import re
import zipfile
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from app.core.doc_templates.markup import _BOLD_RE, _BULLET_RE, _ITALIC_RE, _LINK_RE, paragraphs
from app.core.doc_templates.merge import TOKEN_RE, render
from app.core.doc_templates.pdf import LegalNote, SignatureImage, TableSpec

__all__ = [
    "DOCX_MEDIA_TYPE",
    "MAX_TEMPLATE_BYTES",
    "DocxTemplateError",
    "render_document_docx",
    "template_placeholders",
    "validate_docx_template",
]

logger = logging.getLogger(__name__)

DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
#: Largest uploaded template accepted, compressed.
MAX_TEMPLATE_BYTES = 5 * 1024 * 1024
#: Largest total uncompressed size of an uploaded template (zip bomb guard).
MAX_TEMPLATE_UNCOMPRESSED = 40 * 1024 * 1024
MAX_TEMPLATE_ENTRIES = 2000

SANS_FONT = "Arial"
SERIF_FONT = "Times New Roman"

_BLOCK_RE = re.compile(r"^\s*\{\{\s*block\.([a-z_]+)\s*\}\}\s*$")
_STRUCT_RE = re.compile(r"^\s*\{\{\s*(meta|items|totals|legal)\s*\}\}\s*$")
_ITEM_RE = re.compile(r"\{\{\s*item\.([a-z][a-z0-9_]{0,40})\s*\}\}")
_INLINE_RE = re.compile(f"{_BOLD_RE.pattern}|{_ITALIC_RE.pattern}")


class DocxTemplateError(ValueError):
    """An uploaded file is not a usable Word template."""


def validate_docx_template(data: bytes) -> None:
    """Refuse anything that is not a reasonably sized, well-formed ``.docx``.

    Raises:
        DocxTemplateError: with a short English reason.
    """
    if not data:
        raise DocxTemplateError("empty file")
    if len(data) > MAX_TEMPLATE_BYTES:
        raise DocxTemplateError("template larger than 5 MB")
    if not data.startswith(b"PK"):
        raise DocxTemplateError("not a .docx file")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_TEMPLATE_ENTRIES:
                raise DocxTemplateError("too many parts")
            if sum(i.file_size for i in infos) > MAX_TEMPLATE_UNCOMPRESSED:
                raise DocxTemplateError("template expands beyond 40 MB")
            names = {i.filename for i in infos}
    except zipfile.BadZipFile as exc:
        raise DocxTemplateError("not a .docx file") from exc
    if "word/document.xml" not in names or "[Content_Types].xml" not in names:
        raise DocxTemplateError("not a .docx file")
    if any(n.lower().startswith("word/vbaproject") for n in names):
        raise DocxTemplateError("macro-enabled documents are not accepted")


# ── Inline markup ───────────────────────────────────────────────────────────


def _segments(line: str) -> list[tuple[str, bool, bool]]:
    """``(text, bold, italic)`` pieces of one line of block markup."""
    line = _LINK_RE.sub(lambda m: m.group(1), line)
    out: list[tuple[str, bool, bool]] = []
    pos = 0
    for m in _INLINE_RE.finditer(line):
        if m.start() > pos:
            out.append((line[pos : m.start()], False, False))
        if m.group(1) is not None:
            out.append((m.group(1), True, False))
        else:
            out.append((m.group(2), False, True))
        pos = m.end()
    if pos < len(line):
        out.append((line[pos:], False, False))
    return out


def _add_markup(paragraph: Any, line: str, values: Mapping[str, object], known: Collection[str] | None) -> None:
    for text, bold, italic in _segments(line):
        run = paragraph.add_run(render(text, values, known))
        if bold:
            run.bold = True
        if italic:
            run.italic = True


def _block_paragraphs(
    doc: Any,
    text: str,
    values: Mapping[str, object],
    known: Collection[str] | None,
    *,
    style: Any = None,
    anchor: Any = None,
    size_pt: float | None = None,
) -> list[Any]:
    """Write a block as paragraphs: at the end, or before *anchor* when given."""
    from docx.shared import Pt

    written: list[Any] = []
    bullet_style = _style_or_none(doc, "List Bullet")
    for para in paragraphs(text):
        lines = para.split("\n")
        if all(_BULLET_RE.match(line) for line in lines):
            for line in lines:
                p = anchor.insert_paragraph_before() if anchor is not None else doc.add_paragraph()
                if bullet_style is not None:
                    p.style = bullet_style
                    _add_markup(p, _BULLET_RE.match(line).group(1), values, known)  # type: ignore[union-attr]
                else:
                    if style is not None:
                        p.style = style
                    _add_markup(p, "• " + _BULLET_RE.match(line).group(1), values, known)  # type: ignore[union-attr]
                written.append(p)
            continue
        p = anchor.insert_paragraph_before() if anchor is not None else doc.add_paragraph()
        if style is not None:
            p.style = style
        for n, line in enumerate(lines):
            if n:
                p.add_run().add_break()
            bullet = _BULLET_RE.match(line)
            _add_markup(p, ("• " + bullet.group(1)) if bullet else line, values, known)
        written.append(p)
    if size_pt:
        for p in written:
            for run in p.runs:
                run.font.size = Pt(size_pt)
    return written


def _style_or_none(doc: Any, name: str) -> Any:
    try:
        return doc.styles[name]
    except KeyError:
        return None


# ── Structured pieces ───────────────────────────────────────────────────────


def _move_before(element: Any, anchor: Any) -> None:
    if anchor is not None:
        anchor._p.addprevious(element)


def _add_table(doc: Any, header: Sequence[str], rows: Sequence[Sequence[str]], *, anchor: Any = None) -> Any:
    from docx.shared import Pt

    ncol = max(1, len(header) or (len(rows[0]) if rows else 1))
    table = doc.add_table(rows=0, cols=ncol)
    grid = _style_or_none(doc, "Table Grid")
    if grid is not None:
        table.style = grid
    if header:
        cells = table.add_row().cells
        for i, h in enumerate(list(header)[:ncol]):
            cells[i].text = ""
            run = cells[i].paragraphs[0].add_run(str(h))
            run.bold = True
            run.font.size = Pt(9)
    for row in rows:
        cells = table.add_row().cells
        for i, c in enumerate(list(row)[:ncol]):
            cells[i].text = ""
            run = cells[i].paragraphs[0].add_run("" if c is None else str(c))
            run.font.size = Pt(9)
    _move_before(table._tbl, anchor)
    return table


def _write_meta(doc: Any, meta: Sequence[tuple[str, str]], anchor: Any = None) -> None:
    if meta:
        _add_table(doc, (), [(k, v) for k, v in meta], anchor=anchor)


def _write_items(doc: Any, table: TableSpec | None, anchor: Any = None) -> None:
    if table is not None and table.header:
        _add_table(doc, table.header, table.rows, anchor=anchor)


def _write_totals(doc: Any, totals: Sequence[tuple[str, str]], anchor: Any = None) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    for label, value in totals:
        p = anchor.insert_paragraph_before() if anchor is not None else doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        p.add_run(f"{label}: ")
        p.add_run(str(value)).bold = True


def _write_legal(doc: Any, legal: Sequence[LegalNote], anchor: Any = None) -> None:
    from docx.shared import Pt

    for note in legal:
        p = anchor.insert_paragraph_before() if anchor is not None else doc.add_paragraph()
        p.add_run(note.text).bold = True
        if note.source:
            run = p.add_run(f" ({note.source})")
            run.font.size = Pt(7)


def _write_signature(doc: Any, signature: SignatureImage | None) -> None:
    from docx.shared import Mm, Pt

    if signature is None:
        return
    try:
        doc.add_picture(io.BytesIO(signature.png_bytes), width=Mm(45))
        run = doc.add_paragraph().add_run(signature.label)
        run.font.size = Pt(7)
    except Exception:  # noqa: BLE001 - a bad picture never breaks the document
        logger.warning("doc_templates: signature image skipped in docx", exc_info=True)


def _branding_header(doc: Any) -> None:
    """Logo and company name in the page header of a document without a template."""
    from docx.shared import Mm, Pt

    try:
        from app.core.pdf_branding import _company_name, branded_logo_bytes

        logo = branded_logo_bytes()
        name = _company_name()
    except Exception:  # noqa: BLE001 - branding is decoration, never a failure
        return
    header = doc.sections[0].header
    p = header.paragraphs[0] if header.paragraphs else header.add_paragraph()
    if logo:
        try:
            p.add_run().add_picture(io.BytesIO(logo), height=Mm(12))
            p.add_run("  ")
        except Exception:  # noqa: BLE001 - an SVG or odd raster is skipped
            pass
    if name:
        run = p.add_run(name)
        run.bold = True
        run.font.size = Pt(10)


def _structured(
    doc: Any,
    *,
    blocks: Mapping[str, str],
    values: Mapping[str, object],
    known: Collection[str] | None,
    meta: Sequence[tuple[str, str]],
    table: TableSpec | None,
    totals: Sequence[tuple[str, str]],
    legal: Sequence[LegalNote],
    signature: SignatureImage | None,
    title_fallback: str,
) -> None:
    title = _plain(blocks.get("title") or "", values, known) or title_fallback
    if title:
        doc.add_heading(title, level=1)
    _write_meta(doc, meta)
    for name in ("intro", "body"):
        _block_paragraphs(doc, blocks.get(name) or "", values, known)
    _write_items(doc, table)
    _write_totals(doc, totals)
    _block_paragraphs(doc, blocks.get("terms") or "", values, known)
    _write_legal(doc, legal)
    _block_paragraphs(doc, blocks.get("closing") or "", values, known)
    _write_signature(doc, signature)
    _block_paragraphs(doc, blocks.get("signature") or "", values, known)
    _block_paragraphs(doc, blocks.get("footer") or "", values, known, size_pt=8)


def _plain(text: str, values: Mapping[str, object], known: Collection[str] | None) -> str:
    return "".join(render(t, values, known) for t, _b, _i in _segments(text.replace("\n", " "))).strip()


# ── Template filling ────────────────────────────────────────────────────────


def _set_paragraph_text(paragraph: Any, text: str) -> None:
    """Replace a paragraph's text, keeping the first run's formatting."""
    runs = paragraph.runs
    if not runs:
        paragraph.add_run(text)
        return
    runs[0].text = text
    for run in runs[1:]:
        run._r.getparent().remove(run._r)


def _merge_paragraph(paragraph: Any, values: Mapping[str, object], known: Collection[str] | None) -> None:
    text = paragraph.text
    if "{{" not in text or not TOKEN_RE.search(text):
        return
    _set_paragraph_text(paragraph, render(text, values, known))


def _iter_paragraphs(container: Any) -> list[Any]:
    """Every paragraph in a body, header or footer, table cells included."""
    out = list(container.paragraphs)
    for table in container.tables:
        for row in table.rows:
            for cell in row.cells:
                out.extend(_iter_paragraphs(cell))
    return out


def _item_value(key: str, row: Sequence[str], keys: Sequence[str]) -> str:
    if key in keys:
        idx = list(keys).index(key)
    elif key.startswith("col") and key[3:].isdigit():
        idx = int(key[3:]) - 1
    else:
        return ""
    return str(row[idx]) if 0 <= idx < len(row) and row[idx] is not None else ""


def _repeat_item_rows(doc: Any, table: TableSpec | None) -> bool:
    """Expand every table row that holds ``{{item.*}}`` placeholders. True when one was found."""
    found = False
    rows = list(table.rows) if table is not None else []
    keys = list(getattr(table, "keys", ()) or ()) if table is not None else []
    for tbl in list(doc.tables):
        for row in list(tbl.rows):
            if not _ITEM_RE.search("".join(c.text for c in row.cells)):
                continue
            found = True
            tr = row._tr
            for _ in rows:
                tr.addprevious(copy.deepcopy(tr))
            for new_tr, data in zip(_previous_rows(tr, len(rows)), rows, strict=True):
                for p in _row_paragraphs(new_tr, tbl):
                    if _ITEM_RE.search(p.text):
                        _set_paragraph_text(p, _ITEM_RE.sub(lambda m, d=data: _item_value(m.group(1), d, keys), p.text))
            tr.getparent().remove(tr)
    return found


def _previous_rows(tr: Any, count: int) -> list[Any]:
    out = []
    node = tr
    for _ in range(count):
        node = node.getprevious()
        out.append(node)
    return list(reversed(out))


def _row_paragraphs(tr: Any, table: Any) -> list[Any]:
    from docx.table import _Row

    row = _Row(tr, table)
    return [p for cell in row.cells for p in cell.paragraphs]


def _fill_template(
    doc: Any,
    *,
    blocks: Mapping[str, str],
    values: Mapping[str, object],
    known: Collection[str] | None,
    meta: Sequence[tuple[str, str]],
    table: TableSpec | None,
    totals: Sequence[tuple[str, str]],
    legal: Sequence[LegalNote],
    signature: SignatureImage | None,
    title_fallback: str,
) -> bool:
    """Fill a template in place. Returns whether it had structural placeholders."""
    structural = False
    for p in list(doc.paragraphs):
        text = p.text
        block = _BLOCK_RE.match(text)
        struct = _STRUCT_RE.match(text)
        if block is None and struct is None:
            continue
        structural = True
        if block is not None:
            name = block.group(1)
            content = blocks.get(name) or ""
            if name == "title":
                content = _plain(content, values, known) or title_fallback
            _block_paragraphs(doc, content, values, known, style=p.style, anchor=p)
        else:
            what = struct.group(1)  # type: ignore[union-attr]
            if what == "meta":
                _write_meta(doc, meta, anchor=p)
            elif what == "items":
                _write_items(doc, table, anchor=p)
            elif what == "totals":
                _write_totals(doc, totals, anchor=p)
            else:
                _write_legal(doc, legal, anchor=p)
        p._p.getparent().remove(p._p)
    if _repeat_item_rows(doc, table):
        structural = True
    for p in _iter_paragraphs(doc):
        _merge_paragraph(p, values, known)
    for section in doc.sections:
        for part in (section.header, section.footer, section.first_page_header, section.first_page_footer):
            try:
                for p in _iter_paragraphs(part):
                    _merge_paragraph(p, values, known)
            except Exception:  # noqa: BLE001 - a missing header part is not an error
                continue
    if not structural:
        _structured(
            doc,
            blocks=blocks,
            values=values,
            known=known,
            meta=meta,
            table=table,
            totals=totals,
            legal=legal,
            signature=signature,
            title_fallback=title_fallback,
        )
    return structural


def template_placeholders(data: bytes) -> list[str]:
    """Placeholders a template uses, for the upload summary. Raises on a bad file."""
    from docx import Document

    validate_docx_template(data)
    doc = Document(io.BytesIO(data))
    found: dict[str, None] = {}
    for p in _iter_paragraphs(doc):
        for m in TOKEN_RE.finditer(p.text):
            found.setdefault(m.group(1).strip(), None)
    return list(found)


def render_document_docx(
    *,
    blocks: Mapping[str, str],
    values: Mapping[str, object],
    known: frozenset[str] | set[str] | None = None,
    meta: Sequence[tuple[str, str]] = (),
    table: TableSpec | None = None,
    totals: Sequence[tuple[str, str]] = (),
    legal: Sequence[LegalNote] = (),
    signature: SignatureImage | None = None,
    serif: bool = False,
    title_fallback: str = "",
    template: bytes | None = None,
    language: str | None = None,
) -> bytes:
    """Render a document as DOCX. Same inputs as the PDF renderer, plus an optional template.

    Locked legal notes are always printed: a template that has no ``{{legal}}``
    placeholder gets them appended at the end, so a firm template cannot drop them.

    Raises:
        DocxTemplateError: when *template* is not a usable ``.docx``.
    """
    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import Pt

    if template:
        validate_docx_template(template)
        doc = Document(io.BytesIO(template))
        has_legal = any((m := _STRUCT_RE.match(p.text)) and m.group(1) == "legal" for p in doc.paragraphs)
        structural = _fill_template(
            doc,
            blocks=blocks,
            values=values,
            known=known,
            meta=meta,
            table=table,
            totals=totals,
            legal=legal,
            signature=signature,
            title_fallback=title_fallback,
        )
        if structural and legal and not has_legal:
            _write_legal(doc, legal)
    else:
        doc = Document()
        normal = doc.styles["Normal"]
        face = SERIF_FONT if serif else SANS_FONT
        normal.font.name = face
        normal.font.size = Pt(10)
        rpr = normal.element.get_or_add_rPr()
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is not None:
            fonts.set(qn("w:eastAsia"), face)
        _branding_header(doc)
        _structured(
            doc,
            blocks=blocks,
            values=values,
            known=known,
            meta=meta,
            table=table,
            totals=totals,
            legal=legal,
            signature=signature,
            title_fallback=title_fallback,
        )
    props = doc.core_properties
    title = _plain(blocks.get("title") or "", values, known) or title_fallback
    if title:
        props.title = title[:250]
    if language:
        props.language = language
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
