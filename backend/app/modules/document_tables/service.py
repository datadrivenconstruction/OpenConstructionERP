# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Document tables business logic.

The round trip:

1. ``extract_document`` / ``build_bim_schedule`` find the tables of a source and
   store them as a :class:`DocumentTableSet` (``documents.table.extracted``).
2. ``export`` writes the selected tables to a branded workbook and stores it as
   a schedule document in the project's documents (version 1 of its chain), and
   links source -> schedule through ``file_references``.
3. ``diff_upload`` reads an edited workbook back and diffs it against the
   schedule's current tables. Nothing is stored.
4. ``create_version`` repeats the diff on the same file and, when the user
   confirms, stores the workbook as the next version of the schedule document
   (``documents.table.version_created``).
5. ``push`` maps the rows of one table into a BOQ or a requirement set.

The documents module does the storing: its upload paths own the size cap, the
signature check and the file-version chain, so a schedule version is a document
revision like any other.
"""

from __future__ import annotations

import io
import logging
import re
import uuid
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import publish_after_commit
from app.modules.document_tables.diff import diff_is_empty, diff_tables, summarise
from app.modules.document_tables.models import DocumentTableSet, TableMappingTemplate
from app.modules.document_tables.readers import (
    read_csv_grid,
    read_pdf_grids,
    read_xlsx_grids,
    source_format,
)
from app.modules.document_tables.repository import TableSetRepository
from app.modules.document_tables.tables import as_decimal, canonical_number, normalise_table
from app.modules.document_tables.workbook import build_workbook, read_workbook

logger = logging.getLogger(__name__)

SOURCE_MODULE = "oe_document_tables"
SCHEDULE_TAG = "schedule"
LINK_RELATION = "tables_exported_to"
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_BIM_ROWS_PER_CATEGORY = 5000
MAX_BIM_QUANTITY_COLUMNS = 12

BOQ_FIELDS = ("ordinal", "description", "unit", "quantity", "unit_rate")
BOQ_REQUIRED = ("ordinal", "unit", "quantity")
REQUIREMENT_FIELDS = ("entity", "attribute", "constraint_type", "constraint_value", "unit", "category", "source_ref")
REQUIREMENT_REQUIRED = ("entity", "attribute")
PROCUREMENT_FIELDS = ("description", "unit", "quantity", "unit_rate")
PROCUREMENT_REQUIRED = ("description", "quantity")
_TARGET_FIELDS = {"boq": BOQ_FIELDS, "requirements": REQUIREMENT_FIELDS, "procurement": PROCUREMENT_FIELDS}

# Quantity keys a converter writes, read as the unit they are measured in.
_QUANTITY_UNITS: tuple[tuple[str, str], ...] = (
    ("area", "m2"),
    ("volume", "m3"),
    ("length", "m"),
    ("perimeter", "m"),
    ("height", "m"),
    ("width", "m"),
    ("thickness", "m"),
    ("depth", "m"),
    ("weight", "kg"),
    ("mass", "kg"),
    ("count", "pcs"),
)


def _http(code: int, detail: str) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


def _uuid_or_none(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except (TypeError, ValueError):
        return None


def quantity_unit(key: str) -> str:
    """The unit a quantity key is measured in (``NetArea`` -> ``m2``), ``""`` when unknown."""
    lower = key.lower()
    for word, unit in _QUANTITY_UNITS:
        if word in lower:
            return unit
    return ""


def bim_tables(rows: list[tuple[str | None, str | None, dict | None]]) -> list[dict[str, Any]]:
    """Group element rows ``(category, name, quantities)`` into one table per category.

    Each table has a row per element name with the element count and the sum of
    every numeric quantity, the unit written into the header (``Area [m2]``).
    Pure so it can be tested without a model; the service feeds it in batches.
    """
    agg = _BimAggregate()
    for category, name, quantities in rows:
        agg.add(category, name, quantities)
    return agg.tables()


class _BimAggregate:
    """Running sums per (category, element name), filled one element at a time."""

    def __init__(self) -> None:
        self.sums: dict[str, dict[str, dict[str, Decimal]]] = defaultdict(lambda: defaultdict(dict))
        self.counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        self.keys: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    def add(self, category: str | None, name: str | None, quantities: dict | None) -> None:
        cat = (category or "").strip() or "Uncategorised"
        label = (name or "").strip()
        if label not in self.counts[cat] and len(self.counts[cat]) >= MAX_BIM_ROWS_PER_CATEGORY:
            label = "..."
        self.counts[cat][label] += 1
        for key, raw in (quantities or {}).items():
            value = raw if not isinstance(raw, bool) else None
            number = as_decimal(value) if isinstance(value, (int, float, Decimal, str)) else None
            if number is None:
                continue
            bucket = self.sums[cat][label]
            bucket[key] = bucket.get(key, Decimal(0)) + number
            self.keys[cat][key] += 1

    def tables(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for index, cat in enumerate(sorted(self.counts)):
            keys = sorted(self.keys[cat], key=lambda k: (-self.keys[cat][k], k))[:MAX_BIM_QUANTITY_COLUMNS]
            columns = [
                {"key": "c0", "header": "Name", "kind": "text", "decimal_mark": None},
                {"key": "c1", "header": "Count", "kind": "number", "decimal_mark": "."},
            ]
            for k in keys:
                unit = quantity_unit(k)
                header = f"{k} [{unit}]" if unit else k
                columns.append({"key": f"c{len(columns)}", "header": header, "kind": "number", "decimal_mark": "."})
            rows = []
            for n, label in enumerate(sorted(self.counts[cat]), start=1):
                sums = self.sums[cat].get(label, {})
                cells = [label, str(self.counts[cat][label])]
                cells += [canonical_number(sums[k].quantize(Decimal("0.001"))) if k in sums else "" for k in keys]
                rows.append({"id": f"r{n}", "cells": cells})
            out.append(
                {
                    "index": index,
                    "page": None,
                    "sheet": cat,
                    "title": cat,
                    "columns": columns,
                    "rows": rows,
                    "warnings": [],
                }
            )
        return out


def _assign_row_ids(tables: list[dict[str, Any]], base_tables: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Give rows the user added an id that does not clash with the base table's ids."""
    by_index = {int(t.get("index", 0)): t for t in base_tables}
    out: list[dict[str, Any]] = []
    for table in tables:
        base = by_index.get(int(table.get("index", 0)), {})
        used = {str(r.get("id")) for r in base.get("rows") or []} | {str(r.get("id")) for r in table.get("rows") or []}
        top = max([int(m.group(1)) for u in used if (m := re.fullmatch(r"r(\d+)", u))] or [0])
        rows = []
        for row in table.get("rows") or []:
            rid = str(row.get("id") or "")
            if not rid:
                top += 1
                rid = f"r{top}"
            rows.append({"id": rid, "cells": list(row.get("cells") or [])})
        merged = {**base, **{k: v for k, v in table.items() if k not in ("rows",)}, "rows": rows}
        merged["title"] = base.get("title") or table.get("title") or ""
        out.append(merged)
    return out


class DocumentTablesService:
    """Business logic of the document tables round trip."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = TableSetRepository(session)

    # ── Read ──────────────────────────────────────────────────────────────

    async def get(self, set_id: uuid.UUID) -> DocumentTableSet:
        row = await self.repo.get(set_id)
        if row is None:
            raise _http(status.HTTP_404_NOT_FOUND, "Table set not found")
        return row

    async def list(
        self,
        project_id: uuid.UUID,
        *,
        source_id: str | None = None,
        schedule_document_id: uuid.UUID | None = None,
    ) -> list[DocumentTableSet]:
        return await self.repo.list_for_project(
            project_id, source_id=source_id, schedule_document_id=schedule_document_id
        )

    # ── Extract ───────────────────────────────────────────────────────────

    async def extract_document(
        self,
        document_id: uuid.UUID,
        *,
        user_id: str,
        decimal_hint: str | None = None,
    ) -> DocumentTableSet:
        """Find the tables of a stored PDF, XLSX or CSV document."""
        from app.modules.documents.models import Document

        doc = await self.session.get(Document, document_id)
        if doc is None:
            raise _http(status.HTTP_404_NOT_FOUND, "Document not found")
        fmt = source_format(doc.name, doc.mime_type)
        if fmt is None:
            raise _http(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Tables can be read from PDF, XLSX and CSV documents only.",
            )
        path = self._document_path(doc)
        info: dict[str, Any] = {}
        tables: list[dict[str, Any]] = []
        if fmt == "pdf":
            parsed = await read_pdf_grids(path, filename=doc.name)
            info = {k: parsed[k] for k in ("page_count", "truncated", "error")}
            for index, (page, grid) in enumerate(parsed["grids"]):
                tables.append(normalise_table(grid, index=index, page=page, decimal_hint=decimal_hint))
        elif fmt == "xlsx":
            for index, (sheet, grid) in enumerate(read_xlsx_grids(path.read_bytes())):
                tables.append(normalise_table(grid, index=index, sheet=sheet, decimal_hint=decimal_hint))
        else:
            tables.append(normalise_table(read_csv_grid(path.read_bytes()), index=0, decimal_hint=decimal_hint))
        tables = [t for t in tables if t["columns"]]
        for i, table in enumerate(tables):
            table["index"] = i

        row = DocumentTableSet(
            project_id=doc.project_id,
            source_kind="document",
            source_id=str(doc.id),
            source_name=doc.name,
            source_format=fmt,
            source_version=await self._document_version(doc),
            status="extracted",
            decimal_hint=decimal_hint,
            tables=tables,
            selected=[t["index"] for t in tables],
            current_tables=[],
            info=info,
            created_by=user_id or "",
        )
        await self.repo.add(row)
        self._announce_extracted(row)
        return row

    async def build_bim_schedule(
        self,
        project_id: uuid.UUID,
        model_id: uuid.UUID,
        *,
        user_id: str,
        categories: list[str] | None = None,
    ) -> DocumentTableSet:
        """Element quantities of one model, one table per category, as a table set."""
        from app.modules.bim_hub.models import BIMElement, BIMModel

        model = await self.session.get(BIMModel, model_id)
        if model is None or model.project_id != project_id:
            raise _http(status.HTTP_404_NOT_FOUND, "Model not found")
        stmt = select(BIMElement.element_type, BIMElement.name, BIMElement.quantities).where(
            BIMElement.model_id == model_id
        )
        if categories:
            stmt = stmt.where(BIMElement.element_type.in_(categories))
        agg = _BimAggregate()
        count = 0
        # Streamed in batches: a model can hold hundreds of thousands of elements.
        result = await self.session.stream(stmt.execution_options(yield_per=2000))
        async for category, name, quantities in result:
            agg.add(category, name, quantities)
            count += 1
        tables = agg.tables()
        row = DocumentTableSet(
            project_id=project_id,
            source_kind="bim_model",
            source_id=str(model_id),
            source_name=model.name,
            source_format="bim",
            source_version=count,
            status="extracted",
            tables=tables,
            selected=[t["index"] for t in tables],
            current_tables=[],
            info={"element_count": count},
            created_by=user_id or "",
        )
        await self.repo.add(row)
        self._announce_extracted(row)
        return row

    # ── Export ────────────────────────────────────────────────────────────

    async def export(self, set_id: uuid.UUID, indices: list[int], *, user_id: str) -> DocumentTableSet:
        """Store the selected tables as the schedule document (v1, or the next version on re-export)."""
        row = await self.get(set_id)
        by_index = {int(t.get("index", 0)): t for t in row.tables or []}
        missing = [i for i in indices if i not in by_index]
        if missing:
            raise _http(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Unknown table index: {missing}")
        tables = [by_index[i] for i in sorted(set(indices))]
        report = await self.validate(tables)
        if report["errors"]:
            raise _http(status.HTTP_422_UNPROCESSABLE_CONTENT, report["errors"][0]["message"])
        content = build_workbook(
            tables,
            set_id=str(row.id),
            source_name=row.source_name,
            detail_lines=[f"rev {row.source_version}"] if row.source_version is not None else [],
        )
        await self._store_schedule(row, content, user_id=user_id, notes="export")
        row.selected = [int(t["index"]) for t in tables]
        row.current_tables = tables
        row.status = "exported"
        await self.session.flush()
        return row

    def workbook_bytes(self, row: DocumentTableSet) -> bytes:
        """A fresh workbook of the set's current (or extracted) tables, for a direct download."""
        tables = row.current_tables or [
            t for t in row.tables or [] if int(t.get("index", 0)) in set(row.selected or [])
        ]
        return build_workbook(tables, set_id=str(row.id), source_name=row.source_name)

    def schedule_file_name(self, row: DocumentTableSet) -> str:
        """The schedule document's name; unique per table set so two schedules never share a version chain."""
        stem = Path(row.source_name or "tables").stem[:120] or "tables"
        return f"{stem}_tables_{row.id.hex[:8]}.xlsx"

    # ── Round trip ────────────────────────────────────────────────────────

    async def diff_upload(self, set_id: uuid.UUID, content: bytes) -> dict[str, Any]:
        """Diff an edited workbook against the schedule's current tables. Stores nothing."""
        row = await self.get(set_id)
        uploaded, diffs = self._read_upload(row, content)
        report = await self.validate(uploaded)
        return {
            "set_id": row.id,
            "base_version": row.schedule_version,
            "tables": diffs,
            "totals": summarise(diffs),
            "empty": all(diff_is_empty(d) for d in diffs),
            "validation": report,
        }

    async def create_version(
        self,
        set_id: uuid.UUID,
        content: bytes,
        *,
        user_id: str,
        notes: str | None = None,
    ) -> tuple[DocumentTableSet, dict[str, int]]:
        """Store a confirmed upload as the next version of the schedule document."""
        row = await self.get(set_id)
        if row.schedule_document_id is None:
            raise _http(status.HTTP_409_CONFLICT, "Export the tables before uploading an edited workbook.")
        uploaded, diffs = self._read_upload(row, content)
        if all(diff_is_empty(d) for d in diffs):
            raise _http(status.HTTP_422_UNPROCESSABLE_CONTENT, "The workbook has no changes.")
        report = await self.validate(uploaded)
        if report["errors"]:
            raise _http(status.HTTP_422_UNPROCESSABLE_CONTENT, report["errors"][0]["message"])
        totals = summarise(diffs)
        summary = ", ".join(f"{k}={v}" for k, v in totals.items() if v)
        await self._store_schedule(row, content, user_id=user_id, notes=notes or summary)
        row.current_tables = _assign_row_ids(uploaded, row.current_tables or [])
        await self.session.flush()
        publish_after_commit(
            self.session,
            "documents.table.version_created",
            {
                "project_id": str(row.project_id),
                "set_id": str(row.id),
                "source_kind": row.source_kind,
                "source_id": row.source_id,
                "schedule_document_id": str(row.schedule_document_id),
                "schedule_version": row.schedule_version,
                "totals": totals,
                "user_id": user_id,
            },
            source_module=SOURCE_MODULE,
        )
        return row, totals

    def _read_upload(self, row: DocumentTableSet, content: bytes) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        from app.core.upload_guards import reject_if_xlsx_bomb

        if not row.current_tables:
            raise _http(status.HTTP_409_CONFLICT, "Export the tables before uploading an edited workbook.")
        if not content.startswith(b"PK"):
            raise _http(status.HTTP_422_UNPROCESSABLE_CONTENT, "Upload the workbook as .xlsx.")
        reject_if_xlsx_bomb(content)
        try:
            set_id, uploaded = read_workbook(content, row.current_tables)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001 - any parser failure is a bad upload, not a server error
            raise _http(status.HTTP_422_UNPROCESSABLE_CONTENT, "The workbook could not be read.") from exc
        if set_id and set_id != str(row.id):
            raise _http(status.HTTP_422_UNPROCESSABLE_CONTENT, "This workbook was exported from another table set.")
        by_index = {int(t.get("index", 0)): t for t in row.current_tables}
        diffs: list[dict[str, Any]] = []
        for table in uploaded:
            base = by_index.get(int(table.get("index", 0)))
            if base is None:
                continue
            diff = diff_tables(base, table)
            diff.update(
                index=int(base.get("index", 0)), title=base.get("title") or "", warnings=table.get("warnings", [])
            )
            diffs.append(diff)
        return uploaded, diffs

    # ── Storage and links ─────────────────────────────────────────────────

    async def _store_schedule(self, row: DocumentTableSet, content: bytes, *, user_id: str, notes: str) -> None:
        from app.modules.documents.models import Document
        from app.modules.documents.service import DocumentService

        docs = DocumentService(self.session)
        name = self.schedule_file_name(row)
        upload = UploadFile(file=io.BytesIO(content), filename=name, size=len(content))
        doc: Document | None = None
        if row.schedule_document_id is not None:
            doc = await self.session.get(Document, row.schedule_document_id)
        if doc is None:
            doc = await docs.upload_document(row.project_id, upload, "specification", user_id)
            doc.tags = sorted({*(doc.tags or []), SCHEDULE_TAG})
            doc.metadata_ = {
                **(doc.metadata_ or {}),
                "source_module": "document_tables",
                "table_set_id": str(row.id),
                "source_kind": row.source_kind,
                "source_id": row.source_id,
            }
            doc.description = f"{row.source_name} (rev {row.source_version})" if row.source_version else row.source_name
            await self.session.flush()
            row.schedule_document_id = doc.id
        else:
            await docs.upload_document_revision(doc.id, upload, user_id, notes=notes)
        row.schedule_version = await self._document_version(doc) or 1
        await self._link(row, doc, user_id=user_id)

    async def _link(self, row: DocumentTableSet, schedule: Any, *, user_id: str) -> None:
        """``file_references``: the source revision points at the schedule document it became."""
        try:
            from app.modules.file_references.schemas import FileReferenceCreate
            from app.modules.file_references.service import create_reference

            file_kind = "document" if row.source_kind == "document" else "bim_model"
            label = f"{schedule.name} (rev {row.source_version})" if row.source_version is not None else schedule.name
            async with self.session.begin_nested():
                await create_reference(
                    self.session,
                    FileReferenceCreate(
                        project_id=row.project_id,
                        file_kind=file_kind,
                        file_id=row.source_id,
                        target_type="document",
                        target_id=str(schedule.id),
                        relation=LINK_RELATION,
                        target_label=label[:255],
                    ),
                    _uuid_or_none(user_id),
                )
        except Exception:  # noqa: BLE001 - the link is an index; the schedule version is already stored
            logger.warning("document_tables: file reference for set %s not written", row.id, exc_info=True)

    async def _document_version(self, doc: Any) -> int | None:
        """The current file-version number of a document, else its own version counter."""
        try:
            from app.modules.file_versions.models import FileVersion

            stmt = select(FileVersion.version_number).where(
                FileVersion.file_kind == "document",
                FileVersion.file_id == str(doc.id),
                FileVersion.is_current.is_(True),
            )
            number = (await self.session.execute(stmt)).scalars().first()
            if number:
                return int(number)
        except Exception:  # noqa: BLE001 - file_versions absent: fall back to the document's counter
            logger.debug("document_tables: file version lookup failed", exc_info=True)
        return int(getattr(doc, "version", 1) or 1)

    def _document_path(self, doc: Any) -> Path:
        from app.core.storage import is_within_project_scope, is_within_safe_root
        from app.modules.documents.service import UPLOAD_BASE

        base = Path(UPLOAD_BASE).resolve()
        raw = Path(doc.file_path) if doc.file_path else None
        if raw is None:
            raise _http(status.HTTP_404_NOT_FOUND, "Document file is missing.")
        path = (raw if raw.is_absolute() else base / raw).resolve()
        contained = is_within_safe_root(path, extra_roots=[base]) and is_within_project_scope(
            path, doc.project_id, extra_roots=[base, base.parent]
        )
        if not contained or not path.is_file():
            raise _http(status.HTTP_404_NOT_FOUND, "Document file is missing.")
        return path

    def _announce_extracted(self, row: DocumentTableSet) -> None:
        publish_after_commit(
            self.session,
            "documents.table.extracted",
            {
                "project_id": str(row.project_id),
                "set_id": str(row.id),
                "source_kind": row.source_kind,
                "source_id": row.source_id,
                "source_version": row.source_version,
                "table_count": len(row.tables or []),
                "row_count": sum(len(t.get("rows") or []) for t in row.tables or []),
            },
            source_module=SOURCE_MODULE,
        )

    # ── Validation ────────────────────────────────────────────────────────

    async def validate(self, tables: list[dict[str, Any]], *, locale: str | None = None) -> dict[str, Any]:
        """Run the ``document_tables`` rule set; returns status plus failed results."""
        from app.core.validation.engine import validation_engine
        from app.modules.document_tables.validators import DOCUMENT_TABLES_RULE_SET, register_document_tables_rules

        register_document_tables_rules()
        report = await validation_engine.validate(
            data={"tables": tables},
            rule_sets=[DOCUMENT_TABLES_RULE_SET],
            target_type="document_tables",
            target_id="tables",
            metadata={"locale": locale} if locale else None,
        )

        def pack(results: list[Any]) -> list[dict[str, Any]]:
            return [{"rule_id": r.rule_id, "message": r.message, "element_ref": r.element_ref} for r in results]

        status_value = getattr(report.status, "value", report.status)
        return {"status": str(status_value), "errors": pack(report.errors), "warnings": pack(report.warnings)}

    # ── Mapping templates and push ────────────────────────────────────────

    async def list_templates(self, project_id: uuid.UUID, target: str | None = None) -> list[TableMappingTemplate]:
        return await self.repo.list_templates(project_id, target)

    async def save_template(
        self, project_id: uuid.UUID, name: str, target: str, column_map: dict[str, str], *, user_id: str
    ) -> TableMappingTemplate:
        """Create or overwrite the template of that name and target."""
        _check_map(target, column_map)
        row = await self.repo.find_template(project_id, target, name)
        if row is None:
            row = TableMappingTemplate(
                project_id=project_id, name=name, target=target, column_map=column_map, created_by=user_id or ""
            )
            await self.repo.add(row)
        else:
            row.column_map = dict(column_map)
            await self.session.flush()
        return row

    async def get_template(self, template_id: uuid.UUID) -> TableMappingTemplate:
        row = await self.repo.get_template(template_id)
        if row is None:
            raise _http(status.HTTP_404_NOT_FOUND, "Mapping template not found")
        return row

    async def delete_template(self, template_id: uuid.UUID) -> None:
        await self.repo.delete(await self.get_template(template_id))

    async def push(
        self,
        set_id: uuid.UUID,
        *,
        table_index: int,
        target: str,
        target_id: uuid.UUID | None,
        column_map: dict[str, str],
        user_id: str,
        template_id: uuid.UUID | None = None,
        save_template_as: str | None = None,
        row_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Map the rows of one table into a BOQ, a requirement set or a new draft requisition."""
        row = await self.get(set_id)
        if target == "procurement" and not row.schedule_document_id:
            # Orders are raised from a schedule someone exported and stands behind, not a raw extraction.
            raise _http(status.HTTP_409_CONFLICT, "Export the tables before requisitioning from them.")
        if target != "procurement" and target_id is None:
            raise _http(status.HTTP_422_UNPROCESSABLE_CONTENT, "target_id is required for this target.")
        if template_id is not None:
            template = await self.get_template(template_id)
            if template.project_id != row.project_id or template.target != target:
                raise _http(status.HTTP_422_UNPROCESSABLE_CONTENT, "The mapping template does not fit this target.")
            column_map = {**template.column_map, **column_map}
        _check_map(target, column_map)
        tables = row.current_tables or row.tables or []
        table = next((t for t in tables if int(t.get("index", -1)) == table_index), None)
        if table is None:
            raise _http(status.HTTP_404_NOT_FOUND, "Table not found")
        headers = [str(c.get("header")) for c in table.get("columns") or []]
        unknown = sorted({h for h in column_map.values() if h and h not in headers})
        if unknown:
            raise _http(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Columns not in the table: {unknown}")
        records = [
            (str(r.get("id")), dict(zip(headers, r.get("cells") or [], strict=False)))
            for r in table.get("rows") or []
            if row_ids is None or str(r.get("id")) in row_ids
        ]
        mapped = [(rid, {f: cells.get(h, "") for f, h in column_map.items() if h}) for rid, cells in records]
        if target == "boq":
            created, skipped = await self._push_boq(row, target_id, mapped)
        elif target == "procurement":
            target_id, created, skipped = await self._push_procurement(row, mapped, table, user_id=user_id)
        else:
            created, skipped = await self._push_requirements(row, target_id, mapped, table, user_id=user_id)
        saved_id: uuid.UUID | None = None
        if save_template_as:
            saved = await self.save_template(row.project_id, save_template_as, target, column_map, user_id=user_id)
            saved_id = saved.id
        return {
            "target": target,
            "target_id": target_id,
            "created": created,
            "skipped": skipped,
            "template_id": saved_id,
        }

    async def _push_boq(
        self, row: DocumentTableSet, boq_id: uuid.UUID, mapped: list[tuple[str, dict[str, str]]]
    ) -> tuple[int, list[dict[str, Any]]]:
        from pydantic import ValidationError

        from app.modules.boq.models import BOQ
        from app.modules.boq.schemas import PositionCreate
        from app.modules.boq.service import BOQService
        from app.modules.boq.units import normalise_unit

        boq = await self.session.get(BOQ, boq_id)
        if boq is None or boq.project_id != row.project_id:
            raise _http(status.HTTP_404_NOT_FOUND, "BOQ not found in this project")
        items: list[PositionCreate] = []
        skipped: list[dict[str, Any]] = []
        for rid, values in mapped:
            missing = [f for f in BOQ_REQUIRED if not str(values.get(f, "")).strip()]
            if missing:
                skipped.append({"row_id": rid, "reason": "missing", "fields": missing})
                continue
            quantity = as_decimal(values.get("quantity"))
            rate = as_decimal(values.get("unit_rate")) if values.get("unit_rate") else Decimal(0)
            if quantity is None or rate is None:
                skipped.append({"row_id": rid, "reason": "not_a_number", "fields": ["quantity", "unit_rate"]})
                continue
            unit = normalise_unit(values["unit"]) or values["unit"].strip()
            try:
                items.append(
                    PositionCreate(
                        boq_id=boq_id,
                        ordinal=values["ordinal"].strip()[:50],
                        description=str(values.get("description", ""))[:5000],
                        unit=unit[:20],
                        quantity=float(quantity),
                        unit_rate=rate,
                        source="excel_import",
                        metadata={"document_table_set_id": str(row.id), "row_id": rid},
                    )
                )
            except ValidationError as exc:
                skipped.append({"row_id": rid, "reason": "invalid", "detail": exc.errors()[0].get("msg", "")})
        if items:
            await BOQService(self.session).bulk_add_positions(boq_id, items)
        return len(items), skipped

    async def _push_requirements(
        self,
        row: DocumentTableSet,
        set_id: uuid.UUID,
        mapped: list[tuple[str, dict[str, str]]],
        table: dict[str, Any],
        *,
        user_id: str,
    ) -> tuple[int, list[dict[str, Any]]]:
        from pydantic import ValidationError

        from app.modules.requirements.schemas import RequirementCreate
        from app.modules.requirements.service import RequirementsService

        svc = RequirementsService(self.session)
        req_set = await svc.get_set(set_id)
        if req_set.project_id != row.project_id:
            raise _http(status.HTTP_404_NOT_FOUND, "Requirement set not found in this project")
        page = f" p.{table.get('page')}" if table.get("page") else ""
        items: list[RequirementCreate] = []
        skipped: list[dict[str, Any]] = []
        for rid, values in mapped:
            missing = [f for f in REQUIREMENT_REQUIRED if not str(values.get(f, "")).strip()]
            if missing:
                skipped.append({"row_id": rid, "reason": "missing", "fields": missing})
                continue
            data = {k: str(v).strip() for k, v in values.items() if str(v).strip()}
            data.setdefault("source_ref", f"{row.source_name}{page}"[:500])
            try:
                items.append(RequirementCreate(**data, metadata={"document_table_set_id": str(row.id), "row_id": rid}))
            except ValidationError as exc:
                skipped.append({"row_id": rid, "reason": "invalid", "detail": exc.errors()[0].get("msg", "")})
        if items:
            await svc.bulk_add_requirements(set_id, items, user_id=user_id)
        return len(items), skipped

    async def _push_procurement(
        self,
        row: DocumentTableSet,
        mapped: list[tuple[str, dict[str, str]]],
        table: dict[str, Any],
        *,
        user_id: str,
    ) -> tuple[uuid.UUID | None, int, list[dict[str, Any]]]:
        from pydantic import ValidationError

        from app.modules.boq.units import normalise_unit
        from app.modules.procurement.requisition_service import RequisitionWorkflowService
        from app.modules.procurement.schemas import RequisitionCreate, RequisitionItemIn

        items: list[RequisitionItemIn] = []
        skipped: list[dict[str, Any]] = []
        for rid, values in mapped:
            missing = [f for f in PROCUREMENT_REQUIRED if not str(values.get(f, "")).strip()]
            if missing:
                skipped.append({"row_id": rid, "reason": "missing", "fields": missing})
                continue
            quantity = as_decimal(values.get("quantity"))
            cost = as_decimal(values.get("unit_rate")) if values.get("unit_rate") else Decimal(0)
            if quantity is None or cost is None:
                skipped.append({"row_id": rid, "reason": "not_a_number", "fields": ["quantity", "unit_rate"]})
                continue
            unit_raw = str(values.get("unit", "")).strip()
            try:
                items.append(
                    RequisitionItemIn(
                        description=str(values["description"]).strip()[:500],
                        unit=((normalise_unit(unit_raw) or unit_raw)[:20] or None) if unit_raw else None,
                        quantity_requested=str(quantity),
                        unit_cost=str(cost),
                    )
                )
            except ValidationError as exc:
                skipped.append({"row_id": rid, "reason": "invalid", "detail": exc.errors()[0].get("msg", "")})
        if not items:
            return None, 0, skipped
        label = table.get("title") or f"#{int(table.get('index', 0)) + 1}"
        data = RequisitionCreate(
            project_id=row.project_id,
            title=f"{row.source_name} - {label}"[:500],
            notes=f"document_table_set:{row.id} schedule:{row.schedule_document_id} v{row.schedule_version}",
            items=items,
        )
        req = await RequisitionWorkflowService(self.session).create(data, user_id=user_id)
        return req.id, len(items), skipped


def _check_map(target: str, column_map: dict[str, str]) -> None:
    allowed = _TARGET_FIELDS[target]
    bad = sorted(set(column_map) - set(allowed))
    if bad:
        raise _http(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Unknown target fields: {bad}")
