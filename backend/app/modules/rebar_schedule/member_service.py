# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""One page per reinforced member: its bars, cutting list, tie zones, drawing and inspections."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import t
from app.modules.rebar_schedule.bbs import totals_by_diameter
from app.modules.rebar_schedule.member_math import cutting_list, tie_checks, tie_layout
from app.modules.rebar_schedule.member_validators import RULE_SET
from app.modules.rebar_schedule.models import BarBendingEntry, RebarMember
from app.modules.rebar_schedule.schemas import RebarMemberCreate, RebarMemberUpdate

#: Rows offered in a picker; a project with more is searched in its own register.
_OPTION_LIMIT = 1000


class RebarMemberService:
    """Members of a project and the bars confirmed for them."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def member(self, member_id: uuid.UUID) -> RebarMember:
        row = await self.session.get(RebarMember, member_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail=t("api_errors.rebar_member_not_found"))
        return row

    async def by_name(self, project_id: uuid.UUID, name: str) -> RebarMember | None:
        """The member of that name; without an exact match, one that differs only in case, as for its bars."""
        wanted = name.strip()
        stmt = (
            select(RebarMember)
            .where(RebarMember.project_id == project_id, func.lower(RebarMember.name) == wanted.lower())
            .order_by(case((RebarMember.name == wanted, 0), else_=1), RebarMember.name)
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    # ── Links to other registers ─────────────────────────────────────────

    async def _sheet(self, project_id: uuid.UUID, sheet_id: uuid.UUID) -> Any | None:
        from app.modules.documents.models import Sheet  # noqa: PLC0415

        stmt = select(Sheet).where(Sheet.id == sheet_id, Sheet.project_id == project_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def _inspections(self, project_id: uuid.UUID, ids: list[str] | None = None) -> list[Any]:
        from app.modules.construction_control.models import Inspection  # noqa: PLC0415

        stmt = select(Inspection).where(Inspection.project_id == project_id)
        if ids is not None:
            if not ids:
                return []
            stmt = stmt.where(Inspection.id.in_([uuid.UUID(i) for i in ids]))
        stmt = stmt.order_by(Inspection.inspection_number.desc()).limit(_OPTION_LIMIT)
        return list((await self.session.execute(stmt)).scalars().all())

    async def options(self, project_id: uuid.UUID) -> dict[str, Any]:
        """Current drawing sheets and inspections a member can be linked to."""
        from app.modules.documents.models import Sheet  # noqa: PLC0415

        stmt = (
            select(Sheet)
            .where(Sheet.project_id == project_id, Sheet.is_current.is_(True))
            .order_by(Sheet.sheet_number, Sheet.page_number)
            .limit(_OPTION_LIMIT)
        )
        return {
            "sheets": list((await self.session.execute(stmt)).scalars().all()),
            "inspections": await self._inspections(project_id),
        }

    async def _apply(self, row: RebarMember, fields: dict[str, Any]) -> None:
        """Write the fields; a chosen sheet also stores the number and revision it has now."""
        if "sheet_id" in fields:
            sheet_id = fields.pop("sheet_id")
            sheet = None if sheet_id is None else await self._sheet(row.project_id, sheet_id)
            if sheet_id is not None and sheet is None:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT, detail=t("api_errors.rebar_member_foreign_link")
                )
            row.sheet_id = sheet_id
            row.drawing_number = sheet.sheet_number if sheet else None
            row.drawing_revision = sheet.revision if sheet else None
        if "inspection_ids" in fields:
            ids = [str(i) for i in dict.fromkeys(fields.pop("inspection_ids") or [])]
            if len(await self._inspections(row.project_id, ids)) != len(ids):
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT, detail=t("api_errors.rebar_member_foreign_link")
                )
            row.inspection_ids = ids
        for key, value in fields.items():
            setattr(row, key, value)

    async def _flush(self, row: RebarMember) -> None:
        try:
            async with self.session.begin_nested():
                self.session.add(row)
                await self.session.flush()
        except IntegrityError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=t("api_errors.rebar_member_exists")) from exc

    # ── Writing ──────────────────────────────────────────────────────────

    async def create(self, data: RebarMemberCreate, actor: str | None) -> RebarMember:
        """Add a member and take over the bars the person confirmed."""
        fields = data.model_dump(mode="json", include={"tie_zones", "ties"})
        fields |= data.model_dump(exclude={"project_id", "entry_ids", "tie_zones", "ties"})
        row = RebarMember(project_id=data.project_id, name=data.name, created_by=actor)
        await self._apply(row, fields)
        await self._flush(row)
        await self.link(row, data.entry_ids)
        return row

    async def update(self, row: RebarMember, data: RebarMemberUpdate) -> RebarMember:
        """Change the given fields. The bars and their figures are never touched from here."""
        fields = data.model_dump(exclude_unset=True)
        fields |= data.model_dump(mode="json", include={"tie_zones", "ties"}, exclude_unset=True)
        for key in ("name", "tie_zones", "ties"):
            if key in fields and fields[key] is None:
                fields.pop(key)
        await self._apply(row, fields)
        await self._flush(row)
        return row

    async def delete(self, row: RebarMember) -> None:
        """Remove the member page; its bars stay in the schedule."""
        for bar in await self._bars(row):
            bar.member_id = None
        await self.session.flush()
        await self.session.delete(row)
        await self.session.flush()

    async def link(self, row: RebarMember, entry_ids: list[uuid.UUID]) -> None:
        """Attach schedule bars a person confirmed as belonging to this member."""
        if not entry_ids:
            return
        stmt = select(BarBendingEntry).where(
            BarBendingEntry.id.in_(entry_ids), BarBendingEntry.project_id == row.project_id
        )
        bars = list((await self.session.execute(stmt)).scalars().all())
        if len(bars) != len(set(entry_ids)):
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail=t("api_errors.rebar_member_not_found"))
        if any(b.member_id not in (None, row.id) for b in bars):
            raise HTTPException(status.HTTP_409_CONFLICT, detail=t("api_errors.rebar_bar_taken"))
        for bar in bars:
            bar.member_id = row.id
        await self.session.flush()

    async def unlink(self, row: RebarMember, entry_id: uuid.UUID) -> None:
        bar = await self.session.get(BarBendingEntry, entry_id)
        if bar is None or bar.member_id != row.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail=t("api_errors.rebar_member_not_found"))
        bar.member_id = None
        await self.session.flush()

    # ── Reading ──────────────────────────────────────────────────────────

    async def _bars(self, row: RebarMember) -> list[BarBendingEntry]:
        stmt = select(BarBendingEntry).where(BarBendingEntry.member_id == row.id).order_by(BarBendingEntry.bar_mark)
        return list((await self.session.execute(stmt)).scalars().all())

    async def _candidates(self, project_id: uuid.UUID, name: str) -> list[BarBendingEntry]:
        """Bars that carry the member's name and belong to no member yet."""
        stmt = (
            select(BarBendingEntry)
            .where(
                BarBendingEntry.project_id == project_id,
                BarBendingEntry.member_id.is_(None),
                func.lower(func.trim(BarBendingEntry.member)) == name.strip().lower(),
            )
            .order_by(BarBendingEntry.bar_mark)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def _drawing(self, row: RebarMember) -> dict[str, Any]:
        """The drawing used and whether a newer revision has replaced it."""
        out: dict[str, Any] = {
            "state": "unlinked",
            "number": row.drawing_number,
            "revision": row.drawing_revision,
            "title": None,
            "document_id": None,
            "current_revision": None,
            "current_sheet_id": None,
        }
        if row.sheet_id is None:
            return out
        sheet = await self._sheet(row.project_id, row.sheet_id)
        if sheet is None:
            return {**out, "state": "missing"}
        current = sheet
        if not sheet.is_current:
            from app.modules.documents.models import Sheet  # noqa: PLC0415

            stmt = select(Sheet).where(
                Sheet.project_id == row.project_id,
                Sheet.sheet_number == sheet.sheet_number,
                Sheet.is_current.is_(True),
            )
            current = (await self.session.execute(stmt.limit(1))).scalar_one_or_none()
        same = sheet.is_current and (sheet.revision or "") == (row.drawing_revision or "")
        return {
            **out,
            "state": "current" if same else "changed",
            "title": sheet.sheet_title,
            "document_id": sheet.document_id or None,
            "current_revision": current.revision if current is not None else None,
            "current_sheet_id": current.id if current is not None else None,
        }

    async def page(self, project_id: uuid.UUID, row: RebarMember | None, name: str) -> dict[str, Any]:
        """Everything the member page and its print view show, in one read.

        Without a stored member the bars of that name come back as candidates, so
        the page opens straight from the schedule and a person confirms them.
        """
        candidates = await self._candidates(project_id, name)
        bars = [] if row is None else await self._bars(row)
        totals = totals_by_diameter(bars)
        out: dict[str, Any] = {
            "name": name,
            "member": row,
            "bars": bars,
            "candidates": candidates,
            "cutting_list": cutting_list(bars),
            "totals_by_diameter": totals,
            "total_weight_kg": sum((total["weight_kg"] for total in totals), Decimal("0")),
            "layout": None,
            "tie_checks": [],
            "drawing": None,
            "inspections": [],
            "findings": [],
        }
        if row is None:
            return out
        layout = tie_layout([(Decimal(str(z["length_mm"])), Decimal(str(z["spacing_mm"]))) for z in row.tie_zones])
        checks = (
            tie_checks(layout["tie_count"], [(tie["bar_mark"], tie["per_set"]) for tie in row.ties], bars)
            if layout
            else []
        )
        out |= {
            "layout": layout,
            "tie_checks": checks,
            "drawing": await self._drawing(row),
            "inspections": await self._inspections(project_id, list(row.inspection_ids or [])),
        }
        out["findings"] = await self._findings(project_id, row, out)
        return out

    async def _findings(self, project_id: uuid.UUID, row: RebarMember, page: dict[str, Any]) -> list[dict[str, Any]]:
        from app.core.validation.engine import validation_engine  # noqa: PLC0415
        from app.core.validation.project_context import with_project_context  # noqa: PLC0415

        data = await with_project_context(
            self.session,
            project_id,
            {
                "name": row.name,
                "length_mm": row.length_mm,
                "layout": page["layout"],
                "tie_checks": page["tie_checks"],
                "drawing": page["drawing"],
            },
        )
        report = await validation_engine.validate(
            data=data,
            rule_sets=[RULE_SET],
            target_type="rebar_member",
            target_id=str(row.id),
            project_id=str(project_id),
        )
        return [
            {"rule_id": r.rule_id, "severity": str(r.severity), "message": r.message, "details": r.details}
            for r in report.results
            if not r.passed
        ]
