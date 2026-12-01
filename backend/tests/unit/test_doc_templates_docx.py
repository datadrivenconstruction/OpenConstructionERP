# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""DOCX output of the document generator, read back with python-docx."""

from __future__ import annotations

import io
import zipfile

import pytest
from docx import Document

from app.core.doc_templates.docx import DocxTemplateError, render_document_docx, validate_docx_template
from app.core.doc_templates.pdf import LegalNote, TableSpec

_BLOCKS = {
    "title": "Site instruction {{doc.number}}",
    "intro": "To {{recipient.name}},\n\nplease **rectify** the items below by *{{doc.due_date}}*.",
    "terms": "- First condition\n- Second condition",
    "closing": "Issued by {{entity.legal_name}}",
}
_VALUES = {
    "doc.number": "SI-0007",
    "recipient.name": "Builder Ltd",
    "doc.due_date": "2026-12-15",
    "entity.legal_name": "Client Co",
}
_KNOWN = frozenset(_VALUES)
_TABLE = TableSpec(
    header=["No.", "Remark", "Due"],
    rows=[["1", "Crack in slab C4", "2026-12-10"], ["2", "Missing fire stopping", "2026-12-15"]],
    keys=("no", "remark", "due"),
)


def _text(doc: Document) -> str:
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            parts.extend(cell.text for cell in row.cells)
    return "\n".join(parts)


def _render(**kw: object) -> Document:
    data = render_document_docx(
        blocks=_BLOCKS,
        values=_VALUES,
        known=_KNOWN,
        meta=[("Number", "SI-0007")],
        table=_TABLE,
        legal=[LegalNote("Locked statement", "Pack rule")],
        title_fallback="Notice",
        **kw,  # type: ignore[arg-type]
    )
    assert data.startswith(b"PK")
    return Document(io.BytesIO(data))


def test_structured_docx_carries_every_part() -> None:
    doc = _render()
    text = _text(doc)
    assert doc.paragraphs[0].text == "Site instruction SI-0007"
    assert "To Builder Ltd" in text
    assert "Crack in slab C4" in text and "Missing fire stopping" in text
    assert "Locked statement" in text
    assert "Issued by Client Co" in text
    assert "{{" not in text
    bold = [r.text for p in doc.paragraphs for r in p.runs if r.bold]
    assert "rectify" in bold
    assert doc.core_properties.title == "Site instruction SI-0007"


def test_values_never_become_markup() -> None:
    data = render_document_docx(
        blocks={"intro": "Hello {{recipient.name}}"},
        values={"recipient.name": "**not bold**"},
        known={"recipient.name"},
    )
    doc = Document(io.BytesIO(data))
    runs = [r for p in doc.paragraphs for r in p.runs if "not bold" in r.text]
    assert runs and runs[0].text == "Hello **not bold**" and not runs[0].bold


def _template(build) -> bytes:  # type: ignore[no-untyped-def]
    doc = Document()
    build(doc)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_template_placeholders_split_across_runs_are_filled() -> None:
    def build(doc: Document) -> None:
        doc.sections[0].header.paragraphs[0].text = "Letterhead {{entity.legal_name}}"
        p = doc.add_paragraph()
        p.add_run("Notice {{doc.")
        p.add_run("number}}").bold = True
        doc.add_paragraph("{{block.intro}}")
        doc.add_paragraph("{{items}}")
        doc.add_paragraph("{{legal}}")

    doc = _render(template=_template(build))
    text = _text(doc)
    assert "Notice SI-0007" in text
    assert "To Builder Ltd" in text
    assert "Crack in slab C4" in text
    assert "Locked statement" in text
    assert "{{" not in text
    assert doc.sections[0].header.paragraphs[0].text == "Letterhead Client Co"


def test_template_row_repeat_keeps_the_row() -> None:
    def build(doc: Document) -> None:
        table = doc.add_table(rows=2, cols=2)
        table.rows[0].cells[0].text = "No."
        table.rows[0].cells[1].text = "Remark"
        table.rows[1].cells[0].text = "{{item.no}}"
        table.rows[1].cells[1].text = "{{item.col2}} due {{item.due}}"

    doc = _render(template=_template(build))
    table = doc.tables[0]
    assert len(table.rows) == 3
    assert table.rows[1].cells[0].text == "1"
    assert table.rows[2].cells[1].text == "Missing fire stopping due 2026-12-15"
    # No {{legal}} placeholder, yet the locked note is still printed.
    assert "Locked statement" in _text(doc)


def test_letterhead_only_template_gets_the_whole_content() -> None:
    def build(doc: Document) -> None:
        doc.add_paragraph("Company letterhead")

    doc = _render(template=_template(build))
    text = _text(doc)
    assert text.startswith("Company letterhead")
    assert "Crack in slab C4" in text and "Locked statement" in text


@pytest.mark.parametrize(
    "data",
    [b"", b"not a zip", b"PK\x03\x04broken"],
)
def test_bad_templates_are_refused(data: bytes) -> None:
    with pytest.raises(DocxTemplateError):
        validate_docx_template(data)


def test_macro_template_is_refused() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", "<w:document/>")
        zf.writestr("word/vbaProject.bin", b"\x00")
    with pytest.raises(DocxTemplateError):
        validate_docx_template(buf.getvalue())
