"""Country presets of site notices, the norms adapter and the notice as a Word file (no database)."""

from __future__ import annotations

import io
import sys
import types
import uuid
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from app.core.site_notice_presets import (
    NOTICE_KINDS,
    all_presets,
    get_preset,
    kind_wording,
    number_prefix,
    preset_for_country,
    preset_for_language,
    required_fields,
)

PRESETS = ("ISO", "UK", "DE", "FR", "US", "RU", "KZ", "AE", "CUSTOM")


@pytest.mark.parametrize("code", PRESETS)
def test_every_preset_is_complete(code: str) -> None:
    p = get_preset(code)
    assert p["code"] == code
    assert p["language"] and p["signatures"]
    for kind in NOTICE_KINDS:
        wording = kind_wording(code, kind)
        assert wording["title"].strip(), (code, kind)
        assert wording["legal"], (code, kind)
        assert number_prefix(code, kind)
        # Short standard phrasing only, never a copied statute.
        assert all(len(line) < 400 for line in wording["legal"])


def test_inheritance_and_fallbacks() -> None:
    assert get_preset("nope")["code"] == "ISO"
    assert get_preset("kz")["language"] == get_preset("RU")["language"] == "ru"
    assert get_preset("CUSTOM").get("custom") is True
    assert preset_for_country("GB") == "UK"
    assert preset_for_country("de") == "DE"
    assert preset_for_country(None) == "ISO"
    assert preset_for_language("de") == "DE"
    assert {p["code"] for p in all_presets()} == set(PRESETS)


def test_language_and_wording_per_country() -> None:
    assert "Mängel" in kind_wording("DE", "defect_notice")["title"]
    assert "предписание" in kind_wording("RU", "site_instruction")["title"].lower()
    assert get_preset("FR")["language"] == "fr"


def test_required_fields() -> None:
    assert "norm_ref" in required_fields("RU", "site_instruction")
    assert "norm_ref" in required_fields("KZ", "nonconformance_notice")
    assert "norm_ref" not in required_fields("UK", "site_instruction")
    for code in PRESETS:
        assert "required_action" in required_fields(code, "stop_work_order")


@pytest.mark.asyncio
async def test_norms_adapter_soft_import(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.site_notices import norms

    monkeypatch.setattr(norms, "_PACKAGE", "app.modules._absent_norms_registry")
    assert norms.available() is False
    assert await norms.search(None, "concrete") == []
    assert await norms.cite(None, "x") is None

    pkg = "app.modules._fake_norms_registry"
    service = types.ModuleType(f"{pkg}.service")

    async def search_clauses(session, query, *, country=None, limit=20):  # noqa: ANN001, ANN202
        return [{"id": "c1", "document_code": "EN 1992-1-1", "number": "8.4", "title": "Anchorage"}]

    def cite_clause(session, clause_id):  # noqa: ANN001, ANN202
        return {"clause_id": clause_id, "reference": "EN 1992-1-1, 8.4"}

    service.search_clauses = search_clauses
    service.cite_clause = cite_clause
    monkeypatch.setitem(sys.modules, pkg, types.ModuleType(pkg))
    monkeypatch.setitem(sys.modules, f"{pkg}.service", service)
    monkeypatch.setattr(norms, "_PACKAGE", pkg)
    assert norms.available() is True
    found = await norms.search(None, "anchor", country="DE")
    assert found[0].reference == "EN 1992-1-1 8.4"
    cited = await norms.cite(None, "c1")
    assert cited is not None and cited.reference == "EN 1992-1-1, 8.4"


@pytest.mark.asyncio
async def test_notice_renders_as_word(monkeypatch: pytest.MonkeyPatch) -> None:
    from docx import Document

    from app.core.doc_templates.docx import render_document_docx
    from app.modules.doc_templates import documents as dt_documents
    from app.modules.site_notices import documents

    async def _project(session, project_id):  # noqa: ANN001, ANN202
        return SimpleNamespace(name="Riverside", code="RB")

    monkeypatch.setattr(dt_documents, "_project", _project)
    remark = SimpleNamespace(
        ordinal=1,
        description="Rebar cover below 25 mm",
        location="Slab L2",
        norm_ref="СП 63.13330 п. 10.3",
        required_action="Repair cover",
        due_date=date(2026, 12, 10),
    )
    notice = SimpleNamespace(
        project_id=uuid.uuid4(),
        notice_number="ПР-0001",
        kind="site_instruction",
        preset="RU",
        language="ru",
        subject="Защитный слой",
        recipient_name="ООО Подрядчик",
        sender_name="Инспектор",
        issued_at=datetime(2026, 12, 1, tzinfo=UTC),
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
        response_due_date=date(2026, 12, 10),
        remarks=[remark],
    )
    record = await documents.notice_record(None, notice, "ru")
    assert record.table is not None and "norm" in record.table.keys
    blocks = documents.notice_blocks("RU", "site_instruction")
    data = render_document_docx(
        blocks=blocks,
        values=record.values,
        known=set(record.values),
        meta=record.meta,
        table=record.table,
        totals=[],
        legal=documents.notice_legal("RU", "site_instruction"),
        signature=None,
        serif=False,
        title_fallback="",
        template=None,
        language="ru",
    )
    doc = Document(io.BytesIO(data))
    text = "\n".join(p.text for p in doc.paragraphs)
    cells = "\n".join(c.text for t in doc.tables for row in t.rows for c in row.cells)
    assert "ПР-0001" in cells
    assert "Rebar cover below 25 mm" in cells and "СП 63.13330 п. 10.3" in cells
    assert kind_wording("RU", "site_instruction")["legal"][0][:20] in text


@pytest.mark.parametrize("code", PRESETS)
def test_number_prefixes_distinct_per_preset(code: str) -> None:
    prefixes = [number_prefix(code, kind) for kind in NOTICE_KINDS]
    assert len(set(prefixes)) == len(prefixes), (code, prefixes)
