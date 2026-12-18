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
from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.takeoff import import_cache as cache
from app.modules.takeoff import table_import as ti
from app.modules.takeoff.models import TakeoffMeasurement
from app.modules.takeoff.qty_parse import fmt_decimal, lookup_unit
from app.modules.takeoff.service import TakeoffService

IMPORT_SOURCE = "table_import"
MAX_IMPORT_ROWS = 100_000
INSERT_CHUNK = 2_000  # rows per INSERT; one transaction, so the import stays undoable as one batch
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
        user_id: str = "",
    ) -> dict[str, Any]:
        file_sha = ti.sha256_hex(data)
        tables = await self._tables(user_id, project_id, filename, data, file_sha)
        mapping_in = ti.ImportMapping.from_dict(mapping_raw or {}) if mapping_raw else None
        sheet = _pick_sheet(tables, mapping_in.sheet if mapping_in else None)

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

        result, digest = await self._parsed(user_id, project_id, file_sha, sheet, mapping)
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
            "digest": digest,
        }

    async def _tables(
        self, user_id: str, project_id: uuid.UUID, filename: str, data: bytes, file_sha: str
    ) -> list[ti.SheetTable]:
        tables = cache.get_tables(user_id, str(project_id), file_sha)
        if tables is None:
            try:
                tables = await asyncio.to_thread(ti.read_tables, filename, data)
            except ti.ImportFileError as exc:
                raise _file_error(exc) from exc
            cache.put_tables(user_id, str(project_id), file_sha, tables)
        return tables

    async def _parsed(
        self, user_id: str, project_id: uuid.UUID, file_sha: str, sheet: ti.SheetTable, mapping: ti.ImportMapping
    ) -> tuple[ti.ParseResult, str]:
        signature = cache.mapping_signature(mapping)
        hit = cache.get_parse(user_id, str(project_id), file_sha, sheet.name, signature)
        if hit is not None:
            return hit
        result = await asyncio.to_thread(ti.parse_rows, sheet, mapping)
        digest = await asyncio.to_thread(result.digest, mapping, file_sha)
        cache.put_parse(user_id, str(project_id), file_sha, sheet.name, signature, result, digest)
        return result, digest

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

    def _batch_expr(self, key: str) -> Any:
        return TakeoffMeasurement.metadata_["import"][key].as_string()

    async def _duplicate_batch(self, project_id: uuid.UUID, file_sha: str) -> dict[str, Any] | None:
        for batch in await self.batches(project_id):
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
        job_id: str | None = None,
    ) -> dict[str, Any]:
        file_sha = ti.sha256_hex(data)
        tables = await self._tables(user_id, project_id, filename, data, file_sha)
        mapping = ti.ImportMapping.from_dict(mapping_raw)
        sheet = _pick_sheet(tables, mapping.sheet)
        mapping.sheet = sheet.name
        if not mapping.columns:
            raise _http(422, "import_file:no_columns")
        result, result_digest = await self._parsed(user_id, project_id, file_sha, sheet, mapping)
        if result_digest != digest:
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
        from app.modules.boq.drawing_refs import resolve_provenance  # noqa: PLC0415

        provenance: dict[int, dict[str, Any]] = {}
        total = len(importable)
        linked = 0
        batch: list[dict[str, Any]] = []
        written = 0
        if job_id:
            cache.set_progress(user_id, job_id, 0, total)
        checked: set[tuple[str, str, str]] = set()

        async def check_link(position_id: str, row: Any) -> None:
            """The unit rule of a link, once per position, type and unit."""
            key = (position_id, row.type, row.unit or "m")
            if key in checked or (row.is_deduction and row.type == "area"):
                return
            checked.add(key)
            probe = TakeoffMeasurement(
                project_id=project_id,
                type=row.type,
                measurement_value=row.value,
                measurement_unit=row.unit or "m",
                volume=row.value if row.type == "volume" else None,
                count_value=int(row.value) if row.type == "count" else None,
            )
            await self.takeoff._check_new_link(position_id, probe)  # noqa: SLF001 - the shared link gate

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
            page = r.page or 1
            if page not in provenance:
                provenance[page] = (
                    await resolve_provenance(self.session, project_id, document_id or None, page)
                ).as_columns()
            if entry.get("boq_position_id"):
                await check_link(entry["boq_position_id"], r)
                linked += 1
            batch.append(
                {
                    "project_id": project_id,
                    "document_id": document_id or None,
                    "page": page,
                    "type": r.type,
                    "group_name": group,
                    "group_color": entry.get("color"),
                    "annotation": (r.label or None),
                    "points": [],
                    "measurement_value": value,
                    "measurement_unit": r.unit or "m",
                    "depth": float(r.depth) if r.depth is not None else None,
                    "volume": value if is_vol else None,
                    "perimeter": float(r.perimeter) if r.perimeter is not None else None,
                    "count_value": int(r.value) if is_cnt and r.value is not None else None,
                    "is_deduction": r.is_deduction and r.type == "area",
                    "linked_boq_position_id": entry.get("boq_position_id"),
                    "source": IMPORT_SOURCE,
                    "review_status": "confirmed",
                    "metadata": meta,  # Core insert: column names, not attribute names
                    "created_by": user_id,
                    **provenance[page],
                }
            )
            if len(batch) >= INSERT_CHUNK:
                await self.session.execute(insert(TakeoffMeasurement.__table__), batch)
                written += len(batch)
                batch = []
                if job_id:
                    cache.set_progress(user_id, job_id, written, total)
        if batch:
            await self.session.execute(insert(TakeoffMeasurement.__table__), batch)
            written += len(batch)
        await self.session.flush()
        if job_id:
            cache.set_progress(user_id, job_id, written, total, "done")

        totals: dict[str, Decimal] = {}
        for r in importable:
            totals[r.dimension or ""] = (
                totals.get(r.dimension or "", Decimal(0)) + (-1 if r.is_deduction else 1) * r.value
            )  # type: ignore[operator]
        return {
            "batch_id": batch_id,
            "created": written,
            "skipped": result.stats["skipped"],
            "errors": result.stats["error"],
            "totals": {k: fmt_decimal(v) for k, v in totals.items()},
            "linked": linked,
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
        bid = self._batch_expr("batch_id")
        base = (TakeoffMeasurement.project_id == project_id, TakeoffMeasurement.source == IMPORT_SOURCE)
        stmt = (
            select(
                bid.label("bid"),
                func.count().label("rows"),
                func.count(TakeoffMeasurement.linked_boq_position_id).label("linked"),
                func.max(self._batch_expr("file_name")).label("file_name"),
                func.max(self._batch_expr("file_sha256")).label("sha"),
                func.max(self._batch_expr("imported_at")).label("at"),
            )
            .where(*base, bid.is_not(None))
            .group_by(bid)
        )
        found = (await self.session.execute(stmt)).all()
        if not found:
            return []
        group_rows = (
            await self.session.execute(
                select(bid, TakeoffMeasurement.group_name).where(*base, bid.is_not(None)).distinct()
            )
        ).all()
        groups: dict[str, set[str]] = {}
        for b, g in group_rows:
            groups.setdefault(b, set()).add(g)
        out = [
            {
                "batch_id": r.bid,
                "file_name": r.file_name or "",
                "file_sha256": r.sha or "",
                "created_at": r.at or "",
                "rows": r.rows,
                "groups": sorted(groups.get(r.bid, ())),
                "linked": r.linked,
            }
            for r in found
        ]
        return sorted(out, key=lambda b: b["created_at"], reverse=True)

    async def undo(self, project_id: uuid.UUID, batch_id: str) -> dict[str, Any]:
        where = (
            TakeoffMeasurement.project_id == project_id,
            TakeoffMeasurement.source == IMPORT_SOURCE,
            self._batch_expr("batch_id") == batch_id,
        )
        count, linked = (
            await self.session.execute(
                select(func.count(), func.count(TakeoffMeasurement.linked_boq_position_id)).where(*where)
            )
        ).one()
        if not count:
            raise _http(404, "import_batch_not_found")
        positions = set(
            (await self.session.execute(select(TakeoffMeasurement.linked_boq_position_id).where(*where))).scalars()
        )
        await self.session.execute(delete(TakeoffMeasurement).where(*where))
        await self.session.flush()
        await self.takeoff._resync_positions(positions)  # noqa: SLF001 - the lines lose these shapes
        return {"batch_id": batch_id, "removed": count, "was_linked": linked}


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
