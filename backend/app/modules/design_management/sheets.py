# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Expected sheet sets of design packages and their completeness against the CDE.

A package is a design schedule line (``DesignDeliverable``). Its expected list
(``DesignExpectedSheet``) is typed, generated from a range or the planned
count, or imported from CSV/XLSX. :meth:`SheetSetService.refresh` evaluates
every package of a project in one load and caches the verdict on the
deliverable; when a verdict changes it publishes
``design_management.package.completeness_changed``. A release that carries
revisions of an incomplete package warns or is refused, as the setup's
``completeness_gate`` says.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import delete, func, or_, select

from app.modules.design_management import completeness as cp
from app.modules.design_management.errors import DesignError, conflict
from app.modules.design_management.models import (
    DesignDeliverable,
    DesignDrawing,
    DesignExpectedSheet,
    DesignRole,
    DesignSetup,
)
from app.modules.design_management.service import FRAME_MARKER, DesignService, _s, _uuid, _violation

EVENT_CHANGED = "design_management.package.completeness_changed"
_SHEET_FIELDS = ("title", "required_suitability", "due_date", "required", "sort_order", "note")


def _today() -> date:
    return datetime.now(UTC).date()


@dataclass
class _ProjectView:
    """Everything a project's packages are evaluated from, loaded once."""

    setup: DesignSetup | None
    deliverables: list[DesignDeliverable]
    sheets: dict[uuid.UUID, list[DesignExpectedSheet]]
    candidates: list[tuple[cp.Candidate, dict[str, Any]]]
    originators: dict[uuid.UUID, str]


class SheetSetService:
    """Writes of expected lists and the completeness verdicts built on them."""

    def __init__(self, session: Any, design: DesignService | None = None) -> None:
        self.session = session
        self.design = design or DesignService(session)

    # ── the expected list ─────────────────────────────────────────────────

    async def _deliverable(self, project_id: uuid.UUID, did: Any, *, lock: bool = False) -> DesignDeliverable:
        return await self.design._get(DesignDeliverable, project_id, did, "deliverable_not_found", lock=lock)

    async def sheets(self, project_id: uuid.UUID, did: uuid.UUID) -> list[DesignExpectedSheet]:
        stmt = (
            select(DesignExpectedSheet)
            .where(DesignExpectedSheet.project_id == project_id, DesignExpectedSheet.deliverable_id == did)
            .order_by(DesignExpectedSheet.sort_order, DesignExpectedSheet.code)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def _check_container(self, project_id: uuid.UUID, container_id: Any) -> uuid.UUID | None:
        cid = _uuid(container_id)
        if cid is None:
            return None
        found = await self.design._container_in_project(project_id, cid)
        if found is None:
            raise DesignError("container_not_found", 404)
        return found

    @staticmethod
    def _clean_code(code: Any) -> str:
        text = str(code or "").strip()
        if not text:
            raise DesignError("sheet_code_invalid", 422)
        if len(text) > 255:
            raise DesignError("sheet_code_invalid", 422)
        return text

    async def _taken(self, did: uuid.UUID, exclude: uuid.UUID | None = None) -> set[str]:
        stmt = select(DesignExpectedSheet.id, DesignExpectedSheet.code).where(DesignExpectedSheet.deliverable_id == did)
        return {cp.seq_key(code) for sid, code in (await self.session.execute(stmt)).all() if sid != exclude}

    async def _next_order(self, did: uuid.UUID) -> int:
        stmt = select(func.max(DesignExpectedSheet.sort_order)).where(DesignExpectedSheet.deliverable_id == did)
        return int((await self.session.execute(stmt)).scalar_one() or 0) + 1

    async def add_sheet(self, project_id: uuid.UUID, did: Any, data: dict[str, Any], *, actor_id: uuid.UUID):
        row = await self._deliverable(project_id, did, lock=True)
        code = self._clean_code(data.get("code"))
        if cp.seq_key(code) in await self._taken(row.id):
            raise conflict("sheet_code_taken", detail=code)
        sheet = DesignExpectedSheet(
            project_id=project_id,
            deliverable_id=row.id,
            code=code,
            title=data.get("title") or "",
            required_suitability=data.get("required_suitability"),
            due_date=data.get("due_date"),
            required=bool(data.get("required", True)),
            sort_order=int(data.get("sort_order") or await self._next_order(row.id)),
            container_id=await self._check_container(project_id, data.get("container_id")),
            note=data.get("note") or "",
        )
        self.session.add(sheet)
        await self.session.flush()
        await self.design._audit(actor_id, "design_expected_sheet", sheet.id, "created", code=code)
        await self.refresh(project_id)
        return sheet

    async def patch_sheet(self, project_id: uuid.UUID, sid: Any, data: dict[str, Any], *, actor_id: uuid.UUID):
        sheet = await self.design._get(DesignExpectedSheet, project_id, sid, "sheet_not_found", lock=True)
        if "code" in data:
            code = self._clean_code(data["code"])
            if cp.seq_key(code) in await self._taken(sheet.deliverable_id, exclude=sheet.id):
                raise conflict("sheet_code_taken", detail=code)
            sheet.code = code
        for key in _SHEET_FIELDS:
            if key in data:
                value = data[key]
                setattr(sheet, key, (value or "") if key in ("title", "note") else value)
        if "container_id" in data:
            sheet.container_id = await self._check_container(project_id, data["container_id"])
        await self.session.flush()
        await self.design._audit(actor_id, "design_expected_sheet", sheet.id, "updated", fields=sorted(data))
        await self.refresh(project_id)
        return sheet

    async def delete_sheet(self, project_id: uuid.UUID, sid: Any, *, actor_id: uuid.UUID) -> None:
        sheet = await self.design._get(DesignExpectedSheet, project_id, sid, "sheet_not_found")
        await self.session.delete(sheet)
        await self.session.flush()
        await self.design._audit(actor_id, "design_expected_sheet", sheet.id, "deleted", code=sheet.code)
        await self.refresh(project_id)

    async def _upsert(
        self, project_id: uuid.UUID, row: DesignDeliverable, rows: list[dict[str, Any]], *, replace: bool
    ) -> dict[str, int]:
        existing = {cp.seq_key(s.code): s for s in await self.sheets(project_id, row.id)}
        order = await self._next_order(row.id)
        created = updated = 0
        wanted: set[str] = set()
        for data in rows:
            key = cp.seq_key(data["code"])
            wanted.add(key)
            sheet = existing.get(key)
            if sheet is None:
                self.session.add(
                    DesignExpectedSheet(
                        project_id=project_id,
                        deliverable_id=row.id,
                        code=data["code"],
                        title=data.get("title") or "",
                        required_suitability=data.get("required_suitability"),
                        due_date=data.get("due_date"),
                        required=bool(data.get("required", True)),
                        sort_order=order,
                        note=data.get("note") or "",
                    )
                )
                order += 1
                created += 1
            elif replace or data.get("_overwrite"):
                for key_ in ("title", "required_suitability", "due_date", "required", "note"):
                    if key_ in data and data[key_] not in (None, ""):
                        setattr(sheet, key_, data[key_])
                updated += 1
        removed = 0
        if replace:
            stale = [s.id for k, s in existing.items() if k not in wanted]
            if stale:
                await self.session.execute(delete(DesignExpectedSheet).where(DesignExpectedSheet.id.in_(stale)))
                removed = len(stale)
        await self.session.flush()
        return {"created": created, "updated": updated, "removed": removed}

    async def generate(self, project_id: uuid.UUID, did: Any, data: dict[str, Any], *, actor_id: uuid.UUID):
        """Add ``001``..``012`` (a range) or ``001``..``N`` (the planned count); existing codes are kept."""
        row = await self._deliverable(project_id, did, lock=True)
        if data.get("from_planned_count"):
            start, end = 1, row.planned_count
        else:
            start, end = int(data.get("start") or 1), int(data.get("end") or 0)
        try:
            codes = cp.code_range(
                start,
                end,
                pad=int(data.get("pad", 3)),
                prefix=data.get("prefix") or "",
                suffix=data.get("suffix") or "",
            )
        except ValueError as exc:
            raise DesignError(str(exc), 422) from exc
        template = data.get("title_template") or ""
        rows = [
            {
                "code": code,
                "title": template.replace("{n}", str(n)).replace("{code}", code) if template else "",
                "required_suitability": data.get("required_suitability"),
                "due_date": data.get("due_date"),
            }
            for n, code in zip(range(start, end + 1), codes, strict=True)
        ]
        counts = await self._upsert(project_id, row, rows, replace=False)
        await self.design._audit(actor_id, "design_deliverable", row.id, "sheets_generated", **counts)
        await self.refresh(project_id)
        return counts

    async def import_table(
        self, project_id: uuid.UUID, did: Any, result: cp.ImportResult, *, replace: bool, actor_id: uuid.UUID
    ) -> dict[str, Any]:
        """Apply an imported list. Any row error refuses the whole file, so a half import never happens."""
        row = await self._deliverable(project_id, did, lock=True)
        if result.errors:
            raise DesignError(
                result.errors[0]["code"],
                422,
                violations=[{"kind": "row", "id": str(e["row"]), "label": "", **e} for e in result.errors],
            )
        if not result.rows:
            raise DesignError("import_empty", 422)
        counts = await self._upsert(project_id, row, [r | {"_overwrite": True} for r in result.rows], replace=replace)
        await self.design._audit(actor_id, "design_deliverable", row.id, "sheets_imported", **counts)
        await self.refresh(project_id)
        return counts

    # ── evaluation ────────────────────────────────────────────────────────

    async def _load(self, project_id: uuid.UUID) -> _ProjectView:
        from app.modules.cde.models import DocumentContainer, DocumentRevision

        setup = await self.design.get_setup(project_id)
        deliverables = await self.design._list(DesignDeliverable, project_id, DesignDeliverable.code)
        sheets: dict[uuid.UUID, list[DesignExpectedSheet]] = {}
        stmt = (
            select(DesignExpectedSheet)
            .where(DesignExpectedSheet.project_id == project_id)
            .order_by(DesignExpectedSheet.sort_order, DesignExpectedSheet.code)
        )
        for s in (await self.session.execute(stmt)).scalars():
            sheets.setdefault(s.deliverable_id, []).append(s)
        drawings = {d.container_id: d for d in await self.design._list(DesignDrawing, project_id)}
        disciplines = {d.discipline_code.upper() for d in deliverables if d.discipline_code}
        forms = {d.form_code.upper() for d in deliverables if d.form_code}
        pinned = {s.container_id for rows in sheets.values() for s in rows if s.container_id}
        full_codes = {s.code.strip() for rows in sheets.values() for s in rows}
        scope = [DocumentContainer.id.in_(list(drawings) or [uuid.uuid4()])]
        if pinned:
            scope.append(DocumentContainer.id.in_(list(pinned)))
        if full_codes:
            scope.append(DocumentContainer.container_code.in_(list(full_codes)))
        if disciplines:
            scope.append(func.upper(DocumentContainer.discipline_code).in_(list(disciplines)))
        if forms:
            scope.append(func.upper(DocumentContainer.form_code).in_(list(forms)))
        containers = list(
            (
                await self.session.execute(
                    select(DocumentContainer).where(DocumentContainer.project_id == project_id, or_(*scope))
                )
            ).scalars()
        )
        rev_ids = [c.current_revision_id for c in containers if c.current_revision_id]
        rev_dates: dict[str, str] = {}
        if rev_ids:
            for rid, created in await self.session.execute(
                select(DocumentRevision.id, DocumentRevision.created_at).where(DocumentRevision.id.in_(rev_ids))
            ):
                rev_dates[str(rid)] = created.date().isoformat() if created else ""
        candidates = []
        for c in containers:
            meta = c.metadata_ if isinstance(c.metadata_, dict) else {}
            d = drawings.get(c.id)
            if FRAME_MARKER in meta or (d is not None and d.superseded_by_container_id is not None):
                continue
            cand = cp.Candidate(
                container_id=str(c.id),
                code=c.container_code,
                sequence=c.sequence_number,
                suitability=c.suitability_code,
                cde_state=c.cde_state,
                has_revision=c.current_revision_id is not None,
                revision_date=rev_dates.get(str(c.current_revision_id)) or None,
                revision_id=_s(c.current_revision_id),
                title=(d.title if d is not None and d.title else c.title) or "",
            )
            facts = {
                "deliverable_id": d.deliverable_id if d is not None else None,
                "phase_code": d.phase_code if d is not None else None,
                "discipline": (c.discipline_code or "").upper(),
                "form": (c.form_code or "").upper(),
                "originator": (c.originator_code or "").upper(),
            }
            candidates.append((cand, facts))
        roles = {
            r.id: (r.originator_code or "").upper()
            for r in (
                await self.session.execute(select(DesignRole).where(DesignRole.project_id == project_id))
            ).scalars()
        }
        return _ProjectView(setup, deliverables, sheets, candidates, roles)

    @staticmethod
    def _target(view: _ProjectView, row: DesignDeliverable) -> str | None:
        phase_targets = (view.setup.target_suitability or {}) if view.setup else {}
        return row.target_suitability or phase_targets.get(row.phase_code)

    @staticmethod
    def _scoped(view: _ProjectView, row: DesignDeliverable) -> list[cp.Candidate]:
        """Containers that may hold this package's sheets: linked to it, pinned, or in its naming scope."""
        pinned = {str(s.container_id) for s in view.sheets.get(row.id, []) if s.container_id}
        full = {cp.norm(s.code) for s in view.sheets.get(row.id, [])}
        originator = view.originators.get(row.role_id, "") if row.role_id else ""
        scoped = bool(row.discipline_code or row.form_code or originator)
        out = []
        for cand, f in view.candidates:
            linked = f["deliverable_id"] == row.id
            if linked or cand.container_id in pinned:
                out.append(cp.Candidate(**{**cand.__dict__, "linked": linked}))
                continue
            if f["deliverable_id"] is not None:
                continue  # registered under another package
            in_scope = (
                scoped
                and (not row.discipline_code or f["discipline"] == row.discipline_code.upper())
                and (not row.form_code or f["form"] == row.form_code.upper())
                and (not originator or f["originator"] == originator)
                and (not f["phase_code"] or not row.phase_code or f["phase_code"] == row.phase_code)
            )
            if in_scope or cp.norm(cand.code) in full:
                out.append(cand)
        return out

    def _verdict(self, view: _ProjectView, row: DesignDeliverable, today: date) -> cp.Verdict:
        expected = [
            cp.Expected(
                code=s.code,
                id=str(s.id),
                title=s.title,
                required_suitability=s.required_suitability,
                due_date=s.due_date,
                required=s.required,
                container_id=_s(s.container_id),
            )
            for s in view.sheets.get(row.id, [])
        ]
        return cp.evaluate(
            expected,
            self._scoped(view, row),
            default_target=self._target(view, row),
            today=today,
            planned_count=row.planned_count if row.required else 0,
            waived=row.waived,
        )

    async def refresh(self, project_id: uuid.UUID, *, today: date | None = None) -> dict[uuid.UUID, cp.Verdict]:
        """Evaluate every package of the project, cache the verdicts and announce the ones that changed."""
        return (await self._refresh(project_id, today))[1]

    async def _refresh(
        self, project_id: uuid.UUID, today: date | None = None
    ) -> tuple[_ProjectView, dict[uuid.UUID, cp.Verdict]]:
        await self.design._project_lock(project_id, "completeness")
        view = await self._load(project_id)
        day = today or _today()
        out: dict[uuid.UUID, cp.Verdict] = {}
        for row in view.deliverables:
            verdict = self._verdict(view, row, day)
            out[row.id] = verdict
            summary = verdict.summary()
            previous = row.completeness or {}
            if previous != summary:
                row.completeness = summary
                row.completeness_state = verdict.state
            # A first evaluation of a package without a list is not news.
            first_derived = not previous and (verdict.derived or verdict.state == "no_plan")
            if not first_derived and previous.get("signature", cp.Verdict("no_plan").signature) != verdict.signature:
                self.design._publish(
                    EVENT_CHANGED,
                    project_id=project_id,
                    deliverable_id=row.id,
                    code=row.code,
                    state=verdict.state,
                    previous_state=previous.get("state") or "no_plan",
                    expected=verdict.expected,
                    present=verdict.present,
                    missing=verdict.missing,
                    wrong_status=verdict.wrong_status,
                    extras=verdict.extras,
                )
        await self.session.flush()
        return view, out

    async def package(self, project_id: uuid.UUID, did: Any) -> tuple[DesignDeliverable, cp.Verdict]:
        row = await self._deliverable(project_id, did)
        verdicts = await self.refresh(project_id)
        return row, verdicts[row.id]

    async def overview(self, project_id: uuid.UUID) -> dict[str, Any]:
        """Every package's summary plus the project figures the KPI also reports."""
        verdicts = await self.refresh(project_id)
        rows = await self.design._list(DesignDeliverable, project_id, DesignDeliverable.code)
        packages = [
            {"deliverable_id": str(r.id), "code": r.code, "title": r.title, "phase_code": r.phase_code}
            | verdicts[r.id].summary()
            for r in rows
        ]
        return {"items": packages, "totals": totals(packages)}

    # ── the release gate ──────────────────────────────────────────────────

    async def gate_mode(self, project_id: uuid.UUID) -> str:
        setup = await self.design.get_setup(project_id)
        mode = setup.completeness_gate if setup is not None else "off"
        return mode if mode in cp.GATE_MODES else "warn"

    async def packages_for_revisions(self, project_id: uuid.UUID, revision_ids: list[Any]) -> list[dict[str, Any]]:
        """The packages (with an expected list) whose sheets or linked drawings the revisions belong to."""
        from app.modules.cde.models import DocumentRevision

        ids = [r for r in (_uuid(x) for x in revision_ids or []) if r is not None]
        if not ids:
            return []
        containers = {
            str(c)
            for (c,) in await self.session.execute(
                select(DocumentRevision.container_id).where(DocumentRevision.id.in_(ids))
            )
        }
        view, verdicts = await self._refresh(project_id)
        out = []
        for row in view.deliverables:
            verdict = verdicts[row.id]
            if verdict.derived or verdict.state in ("no_plan", "waived"):
                continue
            mine = {s.container_id for s in verdict.sheets if s.container_id}
            mine |= {c.container_id for c in self._scoped(view, row) if c.linked}
            if mine & containers:
                out.append({"deliverable_id": str(row.id), "code": row.code, "title": row.title} | verdict.summary())
        return out

    async def gate(self, project_id: uuid.UUID, revision_ids: list[Any]) -> dict[str, Any]:
        """``{mode, packages, incomplete}``: what a release of these revisions would ship short."""
        mode = await self.gate_mode(project_id)
        if mode == "off":
            return {"mode": mode, "packages": [], "incomplete": []}
        packages = await self.packages_for_revisions(project_id, revision_ids)
        return {"mode": mode, "packages": packages, "incomplete": [p for p in packages if p["state"] == "incomplete"]}

    async def gate_refusal(self, project_id: uuid.UUID, revision_ids: list[Any]) -> DesignError | None:
        """The refusal a ``block`` gate raises, with each short package and its missing sheets; else ``None``."""
        result = await self.gate(project_id, revision_ids)
        if result["mode"] != "block" or not result["incomplete"]:
            return None
        return DesignError("package_incomplete", 422, violations=gate_violations(result["incomplete"]))


def gate_violations(incomplete: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        _violation(
            "package_incomplete",
            "deliverable",
            p["deliverable_id"],
            p["code"],
            missing=p["missing"],
            wrong_status=p["wrong_status"],
            expected=p["expected"],
            present=p["present"],
        )
        for p in incomplete
    ]


def totals(packages: list[dict[str, Any]]) -> dict[str, Any]:
    """Project figures: planned packages, complete ones, their share and the sheets still missing."""
    planned = [p for p in packages if p["state"] in ("complete", "incomplete")]
    complete = sum(1 for p in planned if p["state"] == "complete")
    missing = sum(max(p["expected"] - p["present"], 0) for p in planned)
    return {
        "packages": len(planned),
        "complete": complete,
        "complete_pct": round(100 * complete / len(planned), 1) if planned else None,
        "missing_sheets": missing,
        "wrong_status_sheets": sum(len(p.get("wrong_status") or []) for p in planned),
        "late_sheets": sum(len(p.get("late") or []) for p in planned),
    }


__all__ = ["EVENT_CHANGED", "SheetSetService", "gate_violations", "totals"]
