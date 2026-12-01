# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Text out of an uploaded norm document, page by page (PDF, DOCX, plain text).

PDF pages are read one at a time through :mod:`app.core.pdf_reader` so a
large code never sits in memory as text and pixels at once. DOCX is read with
``zipfile`` + ``defusedxml`` (paragraph by paragraph); no extra dependency.
"""

from __future__ import annotations

import io
import logging
import zipfile

logger = logging.getLogger(__name__)

MAX_PAGES = 2000
_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class ExtractError(ValueError):
    """The file could not be read as a supported document."""


def _pdf_pages(payload: bytes) -> list[str]:
    from app.core import pdf_reader

    pages: list[str] = []
    try:
        with pdf_reader.open_pdf(payload) as doc:
            for index, page in enumerate(doc):
                if index >= MAX_PAGES:
                    break
                try:
                    pages.append(page.text() or "")
                except Exception:
                    logger.warning("norms import: page %d text read failed", index + 1)
                    pages.append("")
    except Exception as exc:
        raise ExtractError("unreadable_pdf") from exc
    return pages


def _docx_pages(payload: bytes) -> list[str]:
    from defusedxml import ElementTree

    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            xml = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ExtractError("unreadable_docx") from exc
    root = ElementTree.fromstring(xml)
    lines: list[str] = []
    for paragraph in root.iter(f"{_W_NS}p"):
        parts = []
        for node in paragraph.iter():
            if node.tag == f"{_W_NS}t" and node.text:
                parts.append(node.text)
            elif node.tag == f"{_W_NS}tab":
                parts.append(" ")
        lines.append("".join(parts))
    return ["\n".join(lines)]


def extract_pages(payload: bytes, filename: str) -> list[str]:
    """Return the document text as a list of pages (DOCX and text count as one page)."""
    name = (filename or "").lower()
    if name.endswith(".pdf") or payload[:5] == b"%PDF-":
        return _pdf_pages(payload)
    if name.endswith(".docx"):
        return _docx_pages(payload)
    if name.endswith((".txt", ".md")):
        return [payload.decode("utf-8", errors="replace")]
    raise ExtractError("unsupported_file_type")


__all__ = ["ExtractError", "extract_pages"]
