"""Database side of the measurement table import: preview, commit, undo, history.

The parsing itself lives in :mod:`app.modules.takeoff.table_import` (pure, run
in a worker thread). Nothing here trusts the client's numbers: commit re-parses
the uploaded bytes with the confirmed mapping and writes what the parser
produced, guarded by the digest the preview returned.

Imported rows carry no geometry. They are quantities measured outside the
viewer, so they are flagged ``metadata.measured_outside`` and ``source =
'table_import'`` and are never redrawn on a sheet. Link-to-BOQ only records the
link; pushing a quantity into a bill stays the explicit step it always was, so
undoing an import never has a bill to restore.
"""

from __future__ import annotations

import asyncio
import difflib
import re
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.takeoff import table_import as ti
from app.modules.takeoff.models import TakeoffMeasurement
from app.modules.takeoff.qty_parse import fmt_decimal, lookup_unit
from app.modules.takeoff.service import TakeoffService

IMPORT_SOURCE = "table_import"
MAX_IMPORT_ROWS = 20_000
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_WORD = re.compile(r"[^\W_]{3,}", re.UNICODE)


def _http(code: int, detail: str) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


def _file_error(exc: ti.ImportFileError) -> HTTPException:
    code = 413 if exc.code in ("file_too_large", "too_many_rows") else 422
    return _http(code, f"import_file:{exc.code}")


def _pick_sheet(tables: list[ti.SheetTable], name: str | None) -> ti.SheetTable:
    if name:
        for t in tables:
            if t.name == name:
                return t
        raise _http(422, "import_file:sheet_not_found")
    visible = [t for t in tables if not t.hidden] or tables
    # the sheet with the most cells is the report; the others are covers and notes
    return max(visible, key=lambda t: sum(len(r) for r in t.rows))


class TakeoffImportService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.takeoff = TakeoffService(session)

    # ── preview ──────────────────────────────────────────────────────────

    async def preview(
        self,
        *,
        project_id: uuid.UUID,
        filename: str,
        data: bytes,
        mapping_raw: dict[str, Any] | None,
    ) -> dict[str, Any]:
        try:
            tables = await asyncio.to_thread(ti.read_tables, filename, data)
        except ti.ImportFileError as exc:
            raise _file_error(exc) from exc
        mapping_in = ti.ImportMapping.from_dict(mapping_raw or {}) if mapping_raw else None
        sheet = _pick_sheet(tables, mapping_in.sheet if mapping_in else None)
        file_sha = ti.sha256_hex(data)

        suggested = False
        if mapping_in is None or not mapping_in.columns:
            header_row = (
                mapping_in.header_row
                if mapping_in and mapping_raw and mapping_raw.get("header_row")
                else ti.detect_header_row(sheet.rows)
            )
            cols = await asyncio.to_thread(ti.suggest_columns, sheet, header_row)
            mapping = ti.ImportMapping(
                sheet=sheet.name,
                header_row=header_row,
                columns={c.index: c.role for c in cols if c.role != "ignore"},
            )
            if mapping_in is not None:
                mapping.decimal_style = mapping_in.decimal_style
                mapping.default_units = mapping_in.default_units
                mapping.skip_totals = mapping_in.skip_totals
                mapping.fill_down = mapping_in.fill_down
                mapping.negative_as_deduction = mapping_in.negative_as_deduction
                mapping.default_page = mapping_in.default_page
            suggested = True
        else:
            mapping = mapping_in
            mapping.sheet = sheet.name
            cols = await asyncio.to_thread(ti.suggest_columns, sheet, mapping.header_row)
            for c in cols:  # report the roles the user chose, keep the guess as a hint
                c.role = mapping.columns.get(c.index, "ignore")

        result = await asyncio.to_thread(ti.parse_rows, sheet, mapping)
        conditions = ti.condition_summary(result.rows)
        groups = await self._existing_groups(project_id)
        suggestions = await self._boq_suggestions(project_id, conditions)
        for cond in conditions:
            cond["group_match"] = _match_group(cond["name"], groups)
            cond["boq_suggestions"] = suggestions.get(cond["name"], [])
        duplicate = await self._duplicate_batch(project_id, file_sha)

        shown = _sample_rows(result.rows)
        return {
            "file": {"name": filename, "size": len(data), "sha256": file_sha},
            "sheets": [{"name": t.name, "rows": len(t.rows), "hidden": t.hidden} for t in tables],
            "sheet": sheet.name,
            "mapping": mapping.to_dict(),
            "mapping_suggested": suggested,
            "columns": [
                {
                    "index": c.index,
                    "header": c.header,
                    "role": c.role,
                    "confidence": c.confidence,
                    "samples": c.samples,
                    "unit_hint": c.unit_hint,
                }
                for c in cols
            ],
            "header_preview": [[_cell_str(c) for c in r[:30]] for r in sheet.rows[: max(mapping.header_row + 4, 6)]],
            "decimal": [
                {"column": col, "style": style, "certain": certain}
                for col, (style, certain) in sorted(result.styles.items())
            ],
            "stats": result.stats,
            "rows": [r.to_dict() for r in shown],
            "rows_truncated": len(result.rows) > len(shown),
            "conditions": conditions,
            "existing_groups": groups,
            "duplicate_of": duplicate,
            "over_limit": result.stats["importable"] > MAX_IMPORT_ROWS,
            "digest": result.digest(mapping, file_sha),
        }

    async def _existing_groups(self, project_id: uuid.UUID) -> list[dict[str, Any]]:
        stmt = select(TakeoffMeasurement.group_name, TakeoffMeasurement.group_color).where(
            TakeoffMeasurement.project_id == project_id
        )
        rows = (await self.session.execute(stmt)).all()
        seen: dict[str, str | None] = {}
        for name, color in rows:
            if name not in seen or (seen[name] is None and color):
                seen[name] = color
        return [{"name": n, "color": c} for n, c in sorted(seen.items(), key=lambda kv: kv[0].lower())]

    async def _boq_suggestions(
        self, project_id: uuid.UUID, conditions: list[dict[str, Any]]
    ) -> dict[str, list[dict[str, Any]]]:
        if not conditions:
            return {}
        from app.modules.boq.models import BOQ, Position  # noqa: PLC0415 - avoid import cycle

        stmt = (
            select(Position.id, Position.ordinal, Position.description, Position.unit, Position.boq_id)
            .join(BOQ, BOQ.id == Position.boq_id)
            .where(BOQ.project_id == project_id)
            .limit(8000)
        )
        positions = (await self.session.execute(stmt)).all()
        if not positions:
            return {}
        indexed = []
        for pid, ordinal, description, unit, boq_id in positions:
            words = set(_WORD.findall((description or "").lower()))
            if not words:
                continue
            info = lookup_unit(unit)
            indexed.append(
                (str(pid), str(boq_id), ordinal, description or "", unit, words, info.dimension if info else None)
            )
        out: dict[str, list[dict[str, Any]]] = {}
        for cond in conditions:
            cwords = set(_WORD.findall(cond["name"].lower()))
            if not cwords:
                continue
            scored: list[tuple[float, tuple[Any, ...]]] = []
            for item in indexed:
                inter = len(cwords & item[5])
                if not inter:
                    continue
                score = inter / len(cwords | item[5])
                if item[6] == cond["dimension"]:
                    score += 0.15
                elif item[6] is not None:
                    score -= 0.2
                if score >= 0.2:
                    scored.append((score, item))
            scored.sort(key=lambda t: -t[0])
            out[cond["name"]] = [
                {
                    "position_id": it[0],
                    "boq_id": it[1],
                    "ordinal": it[2],
                    "description": it[3][:160],
                    "unit": it[4],
                    "score": round(min(sc, 1.0), 2),
                }
                for sc, it in scored[:3]
            ]
        return out

    async def _import_rows(self, project_id: uuid.UUID) -> list[TakeoffMeasurement]:
        stmt = select(TakeoffMeasurement).where(
            TakeoffMeasurement.project_id == project_id, TakeoffMeasurement.source == IMPORT_SOURCE
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def _duplicate_batch(self, project_id: uuid.UUID, file_sha: str) -> dict[str, Any] | None:
        for batch in _group_batches(await self._import_rows(project_id)):
            if batch["file_sha256"] == file_sha:
                return {"batch_id": batch["batch_id"], "created_at": batch["created_at"], "rows": batch["rows"]}
        return None

    # ── commit ───────────────────────────────────────────────────────────

    async def commit(
        self,
        *,
        project_id: uuid.UUID,
        user_id: str,
        filename: str,
        data: bytes,
        mapping_raw: dict[str, Any],
        conditions_raw: dict[str, Any],
        document_id: str | None,
        digest: str,
        allow_duplicate: bool,
    ) -> dict[str, Any]:
        try:
            tables = await asyncio.to_thread(ti.read_tables, filename, data)
        except ti.ImportFileError as exc:
            raise _file_error(exc) from exc
        mapping = ti.ImportMapping.from_dict(mapping_raw)
        sheet = _pick_sheet(tables, mapping.sheet)
        mapping.sheet = sheet.name
        if not mapping.columns:
            raise _http(422, "import_file:no_columns")
        file_sha = ti.sha256_hex(data)
        result = await asyncio.to_thread(ti.parse_rows, sheet, mapping)
        if result.digest(mapping, file_sha) != digest:
            raise _http(409, "import_changed")
        importable = [r for r in result.rows if r.status in ("ok", "warning") and r.value is not None and r.type]
        if not importable:
            raise _http(422, "import_file:nothing_to_import")
        if len(importable) > MAX_IMPORT_ROWS:
            raise _http(413, "import_file:too_many_rows")
        if not allow_duplicate and await self._duplicate_batch(project_id, file_sha):
            raise _http(409, "import_duplicate")

        await self.takeoff._validate_document_id(document_id or None, project_id)  # noqa: SLF001 - same-project check

        cond_map = self._clean_condition_map(conditions_raw)
        for entry in cond_map.values():
            if entry.get("boq_position_id"):
                await self.takeoff._assert_position_in_project(entry["boq_position_id"], project_id)  # noqa: SLF001

        batch_id = str(uuid.uuid4())
        stamp = datetime.now(UTC).isoformat()
        rows: list[TakeoffMeasurement] = []
        for r in importable:
            entry = cond_map.get(r.condition.strip(), {})
            group = (entry.get("group") or r.condition.strip() or "Imported")[:100]
            value = float(r.value)  # type: ignore[arg-type]
            is_vol = r.type == "volume"
            is_cnt = r.type == "count"
            meta: dict[str, Any] = {
                "measured_outside": True,
                "import": {
                    "batch_id": batch_id,
                    "file_name": filename[:255],
                    "file_sha256": file_sha,
                    "sheet": sheet.name,
                    "row": r.row_no,
                    "source_text": r.source_text[:120],
                    "source_unit": r.source_unit,
                    "unit_assumed": r.unit_assumed,
                    "condition": r.condition[:200],
                    "secondary": r.secondary,
                    "imported_at": stamp,
                },
            }
            if r.floor:
                meta["floor"] = r.floor[:100]
            if r.room:
                meta["room"] = r.room[:150]
            if r.document:
                meta["import"]["document"] = r.document[:200]
            rows.append(
                TakeoffMeasurement(
                    project_id=project_id,
                    document_id=document_id or None,
                    page=r.page or 1,
                    type=r.type,
                    group_name=group,
                    group_color=entry.get("color"),
                    annotation=(r.label or None),
                    points=[],
                    measurement_value=value,
                    measurement_unit=r.unit or "m",
                    depth=float(r.depth) if r.depth is not None else None,
                    volume=value if is_vol else None,
                    perimeter=float(r.perimeter) if r.perimeter is not None else None,
                    count_value=int(r.value) if is_cnt and r.value is not None else None,
                    is_deduction=r.is_deduction and r.type == "area",
                    linked_boq_position_id=entry.get("boq_position_id"),
                    source=IMPORT_SOURCE,
                    review_status="confirmed",
                    metadata_=meta,
                    created_by=user_id,
                )
            )
        for m in rows:
            await self.takeoff._stamp_drawing(m)  # noqa: SLF001 - same provenance stamp every create path applies
        await self.takeoff.measurement_repo.create_bulk(rows)

        totals: dict[str, Decimal] = {}
        for r in importable:
            totals[r.dimension or ""] = (
                totals.get(r.dimension or "", Decimal(0)) + (-1 if r.is_deduction else 1) * r.value
            )  # type: ignore[operator]
        return {
            "batch_id": batch_id,
            "created": len(rows),
            "skipped": result.stats["skipped"],
            "errors": result.stats["error"],
            "totals": {k: fmt_decimal(v) for k, v in totals.items()},
            "linked": sum(1 for m in rows if m.linked_boq_position_id),
        }

    @staticmethod
    def _clean_condition_map(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for name, entry in (raw or {}).items():
            if not isinstance(entry, dict):
                continue
            color = entry.get("color")
            pos = entry.get("boq_position_id")
            if pos:
                try:
                    uuid.UUID(str(pos))
                except ValueError as exc:
                    raise _http(422, "boq_position_id is not a valid UUID") from exc
            out[str(name).strip()] = {
                "group": str(entry.get("group") or "").strip()[:100] or None,
                "color": color if isinstance(color, str) and _HEX.match(color) else None,
                "boq_position_id": str(pos) if pos else None,
            }
        return out

    # ── history and undo ─────────────────────────────────────────────────

    async def batches(self, project_id: uuid.UUID) -> list[dict[str, Any]]:
        return _group_batches(await self._import_rows(project_id))

    async def undo(self, project_id: uuid.UUID, batch_id: str) -> dict[str, Any]:
        rows = [m for m in await self._import_rows(project_id) if _batch_of(m) == batch_id]
        if not rows:
            raise _http(404, "import_batch_not_found")
        linked = sum(1 for m in rows if m.linked_boq_position_id)
        ids = [m.id for m in rows]
        for i in range(0, len(ids), 500):
            await self.session.execute(delete(TakeoffMeasurement).where(TakeoffMeasurement.id.in_(ids[i : i + 500])))
        await self.session.flush()
        return {"batch_id": batch_id, "removed": len(rows), "was_linked": linked}


def _batch_of(m: TakeoffMeasurement) -> str | None:
    meta = m.metadata_ if isinstance(m.metadata_, dict) else {}
    imp = meta.get("import")
    return imp.get("batch_id") if isinstance(imp, dict) else None


def _group_batches(rows: list[TakeoffMeasurement]) -> list[dict[str, Any]]:
    agg: dict[str, dict[str, Any]] = {}
    for m in rows:
        bid = _batch_of(m)
        if not bid:
            continue
        imp = m.metadata_["import"]
        slot = agg.setdefault(
            bid,
            {
                "batch_id": bid,
                "file_name": imp.get("file_name", ""),
                "file_sha256": imp.get("file_sha256", ""),
                "created_at": imp.get("imported_at", ""),
                "rows": 0,
                "groups": set(),
                "linked": 0,
            },
        )
        slot["rows"] += 1
        slot["groups"].add(m.group_name)
        slot["linked"] += 1 if m.linked_boq_position_id else 0
    out = []
    for slot in sorted(agg.values(), key=lambda s: s["created_at"], reverse=True):
        slot["groups"] = sorted(slot["groups"])
        out.append(slot)
    return out


def _match_group(name: str, groups: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Exact (case-insensitive) match first, then a close spelling."""
    low = name.strip().lower()
    if not low:
        return None
    for g in groups:
        if g["name"].strip().lower() == low:
            return {"name": g["name"], "color": g["color"], "exact": True}
    names = {g["name"].lower(): g for g in groups}
    close = difflib.get_close_matches(low, list(names), n=1, cutoff=0.85)
    if close:
        g = names[close[0]]
        return {"name": g["name"], "color": g["color"], "exact": False}
    return None


def _sample_rows(rows: list[ti.ImportRow], limit: int = 300) -> list[ti.ImportRow]:
    """Every problem row first (they are what the user must look at), then a head of the good ones."""
    problems = [r for r in rows if r.status in ("error", "warning", "skipped")][: limit // 2]
    good = [r for r in rows if r.status == "ok"][: limit - len(problems)]
    return sorted(problems + good, key=lambda r: r.row_no)


def _cell_str(c: Any) -> str:
    return "" if c is None else str(c)[:80]
