# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Named company layouts of the bill grid: the custom columns an estimator reuses.

A bill keeps its custom columns (``Sub quote``, ``Markup %``, ``Alternate``) in
``boq.metadata.custom_columns``. A layout is that list saved under a name, so a
new estimate starts with the company's columns instead of rebuilding them. A
layout holds definitions only: no cell values, no project reference.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.i18n import t
from app.modules.boq.models import BOQ
from app.modules.boq.quantity_history_models import BOQLayout

#: Column names that clash with the grid's own fields.
RESERVED_NAMES = frozenset(
    {"ordinal", "description", "unit", "quantity", "unit_rate", "total", "id", "parent_id", "classification"}
)
COLUMN_TYPES = frozenset({"text", "number", "date", "select", "calculated"})
_KEEP = ("name", "display_name", "column_type", "options", "formula", "decimals", "derived", "resource_role")

RULE_NAME_PRESENT = "boq.layout.name_present"
RULE_COLUMNS_PRESENT = "boq.layout.has_columns"
RULE_COLUMN_NAME_UNIQUE = "boq.layout.column_name_unique"
RULE_COLUMN_NAME_RESERVED = "boq.layout.column_name_not_reserved"
RULE_COLUMN_TYPE_KNOWN = "boq.layout.column_type_known"
RULE_CALCULATED_HAS_FORMULA = "boq.layout.calculated_has_formula"


def clean_columns(columns: Any) -> list[dict[str, Any]]:
    """Keep the definition fields of each column, in order, renumbering ``sort_order``."""
    out: list[dict[str, Any]] = []
    for col in columns if isinstance(columns, list) else []:
        if not isinstance(col, dict):
            continue
        kept = {k: col[k] for k in _KEEP if k in col and col[k] is not None}
        kept["name"] = str(kept.get("name", "")).strip()
        kept.setdefault("column_type", "text")
        kept["sort_order"] = len(out)
        out.append(kept)
    return out


def check_layout(name: str, columns: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Findings against a layout; empty when it can be saved and applied."""
    findings: list[dict[str, str]] = []
    if not name.strip():
        findings.append({"rule_id": RULE_NAME_PRESENT})
    if not columns:
        findings.append({"rule_id": RULE_COLUMNS_PRESENT})
    seen: set[str] = set()
    for col in columns:
        cname = str(col.get("name", ""))
        if cname.lower() in RESERVED_NAMES:
            findings.append({"rule_id": RULE_COLUMN_NAME_RESERVED, "column": cname})
        if cname in seen or not cname:
            findings.append({"rule_id": RULE_COLUMN_NAME_UNIQUE, "column": cname})
        seen.add(cname)
        if col.get("column_type") not in COLUMN_TYPES:
            findings.append({"rule_id": RULE_COLUMN_TYPE_KNOWN, "column": cname})
        if col.get("column_type") == "calculated" and not str(col.get("formula") or "").strip():
            findings.append({"rule_id": RULE_CALCULATED_HAS_FORMULA, "column": cname})
    return findings


def merge_columns(
    existing: list[dict[str, Any]], layout_columns: list[dict[str, Any]], *, replace: bool
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Result of applying a layout: ``(columns, added, kept)``.

    Merge keeps every existing column (and its cell values) and appends the layout's
    columns that are not there by name. Replace takes the layout's list as is.
    """
    if replace:
        return clean_columns(layout_columns), [c["name"] for c in layout_columns], []
    have = {str(c.get("name")) for c in existing}
    added = [c for c in layout_columns if c["name"] not in have]
    merged = clean_columns([*existing, *added])
    return merged, [c["name"] for c in added], [c["name"] for c in layout_columns if c["name"] in have]


class LayoutService:
    """Stores, lists and applies named layouts."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_visible(self, owner_id: str) -> list[BOQLayout]:
        """Layouts the user owns plus the shared ones, by name."""
        stmt = (
            select(BOQLayout)
            .where(or_(BOQLayout.owner_id == owner_id, BOQLayout.shared.is_(True)))
            .order_by(BOQLayout.name)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def get(self, layout_id: uuid.UUID, owner_id: str) -> BOQLayout:
        """One visible layout; 404 for a missing or somebody else's private one."""
        row = await self.session.get(BOQLayout, layout_id)
        if row is None or (row.owner_id != owner_id and not row.shared):
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail=t("api_errors.layout_not_found"))
        return row

    async def save(
        self,
        owner_id: str,
        name: str,
        columns: list[dict[str, Any]],
        *,
        description: str = "",
        shared: bool = False,
    ) -> BOQLayout:
        """Save columns under a name; a name already used by the owner is replaced."""
        columns = clean_columns(columns)
        findings = check_layout(name, columns)
        if findings:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"findings": findings})
        existing = (
            await self.session.execute(
                select(BOQLayout).where(BOQLayout.owner_id == owner_id, BOQLayout.name == name.strip())
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing.columns = columns
            existing.description = description
            existing.shared = shared
            await self.session.flush()
            return existing
        row = BOQLayout(owner_id=owner_id, name=name.strip(), description=description, shared=shared, columns=columns)
        self.session.add(row)
        await self.session.flush()
        return row

    async def save_from_boq(
        self, owner_id: str, boq_id: uuid.UUID, name: str, *, description: str = "", shared: bool = False
    ) -> BOQLayout:
        """Save the custom columns of a bill as a layout."""
        boq = await self.session.get(BOQ, boq_id)
        if boq is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="BOQ not found")
        meta = boq.metadata_ if isinstance(boq.metadata_, dict) else {}
        return await self.save(
            owner_id, name, list(meta.get("custom_columns") or []), description=description, shared=shared
        )

    async def apply(
        self, owner_id: str, layout_id: uuid.UUID, boq_id: uuid.UUID, *, replace: bool = False
    ) -> dict[str, Any]:
        """Put a layout's columns on a bill. A locked bill refuses."""
        layout = await self.get(layout_id, owner_id)
        boq = await self.session.get(BOQ, boq_id)
        if boq is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="BOQ not found")
        if boq.is_locked:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="boq_locked")
        meta = dict(boq.metadata_) if isinstance(boq.metadata_, dict) else {}
        merged, added, kept = merge_columns(
            list(meta.get("custom_columns") or []), list(layout.columns), replace=replace
        )
        meta["custom_columns"] = merged
        boq.metadata_ = meta
        flag_modified(boq, "metadata_")
        await self.session.flush()
        return {"columns": merged, "added": added, "kept": kept}

    async def delete(self, layout_id: uuid.UUID, owner_id: str) -> None:
        """Delete a layout; only its owner may."""
        row = await self.session.get(BOQLayout, layout_id)
        if row is None or row.owner_id != owner_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail=t("api_errors.layout_not_found"))
        await self.session.delete(row)
        await self.session.flush()
