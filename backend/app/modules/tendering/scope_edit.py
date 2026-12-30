# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Add bill lines or resources to a tender package, and take them out again.

A draft package is rewritten in place: nobody has seen it. A package that is
out with bidders keeps its scope until an addendum says otherwise, so the same
edit is written down as a draft addendum and takes effect when it is published.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import get_locale
from app.modules.tendering.messages import translate as tender_message
from app.modules.tendering.models import TenderPackage
from app.modules.tendering.package_contents import (
    SCOPE_KEY,
    SCOPE_KINDS,
    ResourceScope,
    line_components,
    read_scope,
    scope_to_metadata,
)

logger = logging.getLogger(__name__)

#: Bidders have these; an edit goes through an addendum.
ISSUED_STATES = frozenset({"issued", "collecting"})
#: States in which the contents of a package may still change at all.
EDITABLE_STATES = ISSUED_STATES | {"draft"}
MAX_ADDENDUM_CHANGES = 2000

#: Bill line -> component keys, or None for the whole line.
Pick = Mapping[str, frozenset[str] | None]


class EmptyScopeError(ValueError):
    """The edit would leave a package without a line, which reads as the whole bill."""


@dataclass
class ScopeEdit:
    """The package metadata after an edit, and what the edit really changed."""

    metadata: dict[str, Any]
    added: dict[str, frozenset[str] | None] = field(default_factory=dict)
    removed: dict[str, frozenset[str] | None] = field(default_factory=dict)

    @property
    def changed(self) -> bool:
        return bool(self.added or self.removed)


def template_line(position: Any) -> dict[str, Any]:
    """One row of ``line_item_template``: a bill line as it stood when it joined the package."""
    from app.modules.tendering.service import is_heading_row

    def money(raw: object) -> str:
        try:
            value = Decimal(str(raw)) if raw is not None else Decimal("0")
        except ArithmeticError:
            return "0"
        return format(value if value.is_finite() else Decimal("0"), "f")

    return {
        "position_id": str(position.id),
        "description": getattr(position, "description", "") or "",
        "unit": getattr(position, "unit", "") or "",
        "quantity": money(getattr(position, "quantity", "0")),
        "unit_rate": money(getattr(position, "unit_rate", "0")),
        "total": money(getattr(position, "total", "0")),
        # A heading groups the lines under it; nobody prices it.
        "kind": "section" if is_heading_row(position) else "item",
    }


def included_keys(position: Any, scope: ResourceScope | None) -> frozenset[str]:
    """The components of a line the package covers."""
    return frozenset(c.key for c in line_components(position, scope) if c.included)


def edit_scope(positions: Iterable[Any], metadata: Mapping[str, Any] | None, add: Pick, remove: Pick) -> ScopeEdit:
    """Apply an edit to the scope of a package.

    ``positions`` are all rows of the package's bill in bill order. Lines and
    resources that are already in, or already out, are left alone and not
    reported as changed.

    Raises:
        EmptyScopeError: when no line would be left.
    """
    from app.modules.tendering.service import _scope_position_ids, is_heading_row

    meta = dict(metadata or {})
    rows = {str(p.id): p for p in positions}
    declared = _scope_position_ids(meta)
    scope = read_scope(meta)
    inside = {pid for pid in rows if not declared or pid in declared}
    lines = {pid: included_keys(rows[pid], scope) for pid in inside if not is_heading_row(rows[pid])}
    before = set(lines)
    kinds = set(SCOPE_KINDS) if scope is None else set(scope.kinds)
    edit = ScopeEdit(meta)

    for pid, keys in add.items():
        position = rows.get(pid)
        if position is None or is_heading_row(position):
            continue
        components = line_components(position, None)
        every = frozenset(c.key for c in components)
        new = (every if keys is None else keys & every) - lines.get(pid, frozenset())
        if pid in lines and not new:
            continue
        if keys is not None and not new:
            continue
        lines[pid] = lines.get(pid, frozenset()) | new
        kinds.update(c.kind for c in components if c.key in new)
        edit.added[pid] = None if pid not in before and new == every else new

    for pid, keys in remove.items():
        if pid not in lines:
            continue
        kept = frozenset() if keys is None else lines[pid] - keys
        if keys is not None and kept == lines[pid]:
            continue
        if kept:
            edit.removed[pid] = lines[pid] - kept
            lines[pid] = kept
        else:
            edit.removed[pid] = None
            del lines[pid]
            inside.discard(pid)

    if not edit.changed:
        return edit
    if not lines:
        raise EmptyScopeError

    excluded: dict[str, set[str]] = {}
    old = scope.excluded if scope is not None else {}
    for pid, kept in lines.items():
        left_out = {c.key for c in line_components(rows[pid], None) if c.kind in kinds and c.key not in kept}
        excluded[pid] = left_out | (set(old.get(pid, frozenset())) - kept)
    stored = scope_to_metadata(kinds, excluded)
    meta.pop(SCOPE_KEY, None)
    if stored is not None:
        meta[SCOPE_KEY] = stored
    if set(lines) != before:
        _rewrite_lines(meta, rows, inside, set(lines), before)
    return edit


def _rewrite_lines(
    meta: dict[str, Any], rows: dict[str, Any], inside: set[str], lines: set[str], before: set[str]
) -> None:
    """Bring every list of bill lines the metadata carries in step with ``lines``."""
    joined, gone = lines - before, before - lines
    with_lines: set[str] = set()
    for pid in lines:
        parent = getattr(rows[pid], "parent_id", None)
        while parent is not None and str(parent) in rows and str(parent) not in with_lines:
            with_lines.add(str(parent))
            parent = getattr(rows[str(parent)], "parent_id", None)
    parents = {str(p.parent_id) for p in rows.values() if getattr(p, "parent_id", None) is not None}
    # A heading whose last line left goes with it.
    gone |= {pid for pid in inside - lines if pid in parents and pid not in with_lines}

    order = {pid: number for number, pid in enumerate(rows)}
    template = meta.get("line_item_template")
    flat = meta.get("scope_position_ids")
    if isinstance(template, list) or not isinstance(flat, list):
        entries = [e for e in template or [] if isinstance(e, dict) and str(e.get("position_id") or "") not in gone]
        if not template:
            entries = [template_line(rows[pid]) for pid in rows if pid in (inside | lines) - gone]
        else:
            entries += [template_line(rows[pid]) for pid in rows if pid in joined]
        entries.sort(key=lambda e: order.get(str(e.get("position_id") or ""), len(order)))
        meta["line_item_template"] = entries
        meta["included_position_count"] = len(entries)
    if isinstance(flat, list):
        kept = [str(v) for v in flat if str(v) not in gone]
        meta["scope_position_ids"] = kept + [pid for pid in rows if pid in joined and pid not in kept]
    if isinstance(meta.get("source_position_ids"), list):
        picked = [str(v) for v in meta["source_position_ids"] if str(v) not in gone]
        meta["source_position_ids"] = picked + [pid for pid in rows if pid in joined and pid not in picked]
    if meta.get("source_section_ids"):
        # The package no longer matches the sections it was raised over; they are read from its lines.
        meta["source_section_ids"] = []


def picks_of_changes(changes: Iterable[Mapping[str, Any]], op: str) -> dict[str, frozenset[str] | None]:
    """The bill lines and resources the ``op`` changes of an addendum name."""
    out: dict[str, frozenset[str] | None] = {}
    for change in changes:
        pid = str(change.get("position_id") or "")
        if change.get("op") != op or not pid:
            continue
        keys = change.get("component_keys")
        named = frozenset(str(k) for k in keys) if isinstance(keys, list) and keys else None
        out[pid] = None if named is None or out.get(pid, named) is None else named | (out.get(pid) or frozenset())
    return out


def _pending(metadata: Mapping[str, Any], op: str) -> dict[str, frozenset[str] | None]:
    """What the unpublished addenda of a package will add (or delete)."""
    out: dict[str, frozenset[str] | None] = {}
    addenda = metadata.get("addenda")
    for entry in addenda if isinstance(addenda, list) else []:
        if not isinstance(entry, dict) or entry.get("published_at"):
            continue
        for pid, keys in picks_of_changes(entry.get("boq_changes") or [], op).items():
            held = out.get(pid, frozenset())
            out[pid] = None if keys is None or held is None else held | keys
    return out


def with_pending_additions(positions: Iterable[Any], metadata: Mapping[str, Any] | None, state: str) -> dict[str, Any]:
    """The scope once every unpublished addendum is out, deletions left aside.

    What waits in a draft addendum is spoken for: nobody else should request it.
    What waits to be deleted is still with the bidders.
    """
    meta = dict(metadata or {})
    add = _pending(meta, "add") if state in EDITABLE_STATES else {}
    return edit_scope(positions, meta, add, {}).metadata if add else meta


def _without_pending_removals(positions: Iterable[Any], metadata: Mapping[str, Any]) -> dict[str, Any]:
    """The scope once the drafted deletions are out."""
    gone = _pending(metadata, "delete")
    return edit_scope(positions, metadata, {}, gone).metadata if gone else dict(metadata)


def refuse(code: str, http_status: int = status.HTTP_409_CONFLICT, **params: Any) -> HTTPException:
    """A refusal the screen words from ``api_errors.<code>``."""
    return HTTPException(status_code=http_status, detail={"code": code, "params": params, **params})


@dataclass
class ScopeChange:
    """What :meth:`ScopeEditor.change` did."""

    package: TenderPackage
    added: int
    removed: int
    addendum_id: str | None = None
    revision_no: int | None = None


class ScopeEditor:
    """Edits the contents of one package, in place or through an addendum."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def lock(self, package_id: uuid.UUID) -> TenderPackage:
        """The package, locked: two edits of its metadata must not overwrite each other."""
        row = await self.session.execute(
            select(TenderPackage)
            .where(TenderPackage.id == package_id)
            .with_for_update(of=TenderPackage)
            .execution_options(populate_existing=True)
        )
        package = row.unique().scalar_one_or_none()
        if package is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=tender_message("errors.package_not_found", locale=get_locale()),
            )
        return package

    async def change(
        self,
        package_id: uuid.UUID,
        add: Pick,
        remove: Pick,
        *,
        note: Mapping[str, Any] | None = None,
        user_id: str | None = None,
    ) -> ScopeChange:
        """Add and remove contents.

        Raises 409 ``tender_scope.closed`` once offers are being decided on,
        ``tender_scope.last_line`` when nothing would be left and
        ``tender_scope.no_change`` when the package already is as asked.
        """
        from app.modules.boq.repository import PositionRepository

        package = await self.lock(package_id)
        meta = dict(package.metadata_ or {})
        if package.status not in EDITABLE_STATES or meta.get("cancelled_at"):
            raise refuse("tender_scope.closed", name=package.name)
        if package.boq_id is None:
            raise refuse("tender_scope.no_bill", name=package.name)
        positions = await PositionRepository(self.session).list_all_for_boq(package.boq_id)
        rows = {str(p.id): p for p in positions}
        unknown = [pid for pid in (*add, *remove) if pid not in rows]
        if unknown:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"code": "unknown_positions", "position_ids": unknown[:20]},
            )
        issued = package.status in ISSUED_STATES
        # A line that waits in a draft addendum is not added a second time.
        base = with_pending_additions(positions, meta, package.status) if issued else meta
        try:
            edit = edit_scope(positions, base, add, {})
            base = _without_pending_removals(positions, meta) if issued else edit.metadata
            taken = edit_scope(positions, base, {}, remove)
        except EmptyScopeError as exc:
            raise refuse("tender_scope.last_line", name=package.name) from exc
        if not edit.added and not taken.removed:
            raise refuse("tender_scope.no_change", name=package.name)

        result = ScopeChange(package, len(edit.added), len(taken.removed))
        if issued:
            entry = await self._addendum(package, rows, edit.added, taken.removed)
            result.addendum_id, result.revision_no = entry.id, entry.revision_no
            meta = dict(package.metadata_ or {})
        else:
            meta = taken.metadata
        package.metadata_ = {**meta, **(note or {})}
        await self.session.flush()
        await self._log(result, user_id)
        return result

    async def _addendum(self, package: TenderPackage, rows: dict[str, Any], added: Pick, removed: Pick) -> Any:
        from app.modules.projects.repository import ProjectRepository
        from app.modules.tendering.addendum_email import scope_addendum_title
        from app.modules.tendering.schemas import AddendumBOQChange, AddendumCreate
        from app.modules.tendering.service import TenderingService

        if len(added) + len(removed) > MAX_ADDENDUM_CHANGES:
            raise refuse("tender_scope.too_many", count=MAX_ADDENDUM_CHANGES)

        def change(op: str, pid: str, keys: frozenset[str] | None) -> AddendumBOQChange:
            row = rows[pid]
            text = (row.description or "").strip()
            if keys is not None:
                names = [c.name for c in line_components(row, None) if c.key in keys]
                text = f"{text}: {', '.join(dict.fromkeys(names))}"
            quantity = str(row.quantity)
            return AddendumBOQChange(
                op=op,
                position_id=pid,
                ordinal=(row.ordinal or "")[:60],
                description=text[:2000],
                unit=(row.unit or "")[:30],
                quantity_before=None if op == "add" else quantity,
                quantity_after=quantity if op == "add" else None,
                component_keys=sorted(keys) if keys is not None else None,
            )

        project = await ProjectRepository(self.session).get_by_id(package.project_id)
        return await TenderingService(self.session).create_addendum(
            package.id,
            AddendumCreate(
                title=scope_addendum_title(getattr(project, "locale", None)),
                boq_changes=[
                    *(change("add", pid, keys) for pid, keys in added.items()),
                    *(change("delete", pid, keys) for pid, keys in removed.items()),
                ],
            ),
        )

    async def _log(self, result: ScopeChange, user_id: str | None) -> None:
        from app.modules.tendering.addenda import AddendaService

        await AddendaService(self.session).audit(
            user_id,
            result.package,
            "scope_changed" if result.addendum_id is None else "scope_change_drafted",
            {"added": result.added, "removed": result.removed, "addendum_id": result.addendum_id},
        )
        logger.info(
            "Tender package scope: package=%s added=%d removed=%d addendum=%s",
            result.package.id,
            result.added,
            result.removed,
            result.addendum_id,
        )
