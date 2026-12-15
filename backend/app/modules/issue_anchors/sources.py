# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Registry of the record types that carry a location anchor.

Each :class:`AnchorSource` names where a record type keeps its anchor and how
to read its number, title and status, so the sheet and model overlays can treat
every type the same way. A future issue type registers here: add a nullable
``location_anchor`` JSON column and an indexed ``anchor_document_id`` to its
table, then call :func:`register_source`.

Owning modules are imported lazily: a disabled module contributes nothing.
"""

from __future__ import annotations

import importlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AnchorSource:
    """How one record type stores its anchor and how it reads."""

    kind: str
    models_module: str
    model_name: str
    title_attr: str
    number_attr: str | None
    priority_attr: str | None
    status_attr: str
    #: Lower-cased statuses that mean the record is done.
    closed_statuses: frozenset[str]
    #: Column holding the anchored sheet's document id; ``None`` when the
    #: record keeps its anchor only in metadata (no sheet pins).
    document_column: str | None
    #: Where the anchor JSON lives: a column name or ``metadata:<key>``.
    anchor_store: str
    record_route: Callable[[str], str]

    def model(self) -> Any | None:  # noqa: ANN401 - ORM class
        """The ORM class, or ``None`` when its module is not installed."""
        try:
            return getattr(importlib.import_module(self.models_module), self.model_name)
        except Exception:  # noqa: BLE001 - optional module
            logger.debug("issue_anchors: %s model unavailable", self.kind, exc_info=True)
            return None

    def read_anchor(self, row: Any) -> dict[str, Any] | None:  # noqa: ANN401 - ORM row
        """The stored anchor dict of ``row``, with a punch pin folded in."""
        if self.anchor_store.startswith("metadata:"):
            meta = getattr(row, "metadata_", None) or {}
            raw = meta.get(self.anchor_store.split(":", 1)[1])
        else:
            raw = getattr(row, self.anchor_store, None)
        anchor = dict(raw) if isinstance(raw, dict) else None
        if self.kind == "punch":
            anchor = _fold_punch_pin(row, anchor)
        return anchor

    def write_anchor(self, row: Any, anchor: dict[str, Any] | None) -> None:  # noqa: ANN401 - ORM row
        """Store ``anchor`` on ``row`` and keep the indexed document column in step."""
        sheet = (anchor or {}).get("sheet") or None
        if self.anchor_store.startswith("metadata:"):
            key = self.anchor_store.split(":", 1)[1]
            meta = dict(getattr(row, "metadata_", None) or {})
            if anchor is None:
                meta.pop(key, None)
            else:
                meta[key] = anchor
            row.metadata_ = meta
        else:
            setattr(row, self.anchor_store, anchor)
        if self.kind == "punch":
            # The punch pin columns stay the source of truth for older readers.
            row.document_id = sheet["document_id"] if sheet else None
            row.page = sheet["page"] if sheet else None
            row.location_x = sheet["x"] if sheet else None
            row.location_y = sheet["y"] if sheet else None
        elif self.document_column:
            setattr(row, self.document_column, sheet["document_id"] if sheet else None)

    def status_bucket(self, row: Any) -> str:  # noqa: ANN401 - ORM row
        """``closed`` when the record is done, else ``open``."""
        status = str(getattr(row, self.status_attr, "") or "").strip().lower()
        return "closed" if status in self.closed_statuses else "open"

    def number(self, row: Any) -> str | None:  # noqa: ANN401 - ORM row
        """Human-facing number, when the type has one."""
        if not self.number_attr:
            return None
        value = getattr(row, self.number_attr, None)
        if value is None:
            return None
        return f"#{value}" if isinstance(value, int) else str(value)


def _fold_punch_pin(row: Any, anchor: dict[str, Any] | None) -> dict[str, Any] | None:  # noqa: ANN401
    """Punch items keep their pin in columns; expose it as a sheet anchor."""
    x, y = getattr(row, "location_x", None), getattr(row, "location_y", None)
    doc = getattr(row, "document_id", None)
    if doc and x is not None and y is not None:
        anchor = dict(anchor or {})
        sheet = dict(anchor.get("sheet") or {})
        sheet.update({"document_id": str(doc), "page": int(getattr(row, "page", None) or 1), "x": x, "y": y})
        anchor["sheet"] = sheet
        anchor.setdefault("origin", "manual")
    elif anchor is not None and anchor.get("sheet"):
        # The pin columns were cleared by the punch module itself: the sheet is gone.
        anchor = {k: v for k, v in anchor.items() if k != "sheet"}
    if anchor is not None and not anchor.get("sheet") and not anchor.get("model"):
        return None
    return anchor


def _q(value: str) -> str:
    return quote(value, safe="")


_SOURCES: dict[str, AnchorSource] = {}


def register_source(source: AnchorSource) -> None:
    """Register (or replace) an anchored record type."""
    _SOURCES[source.kind] = source


def get_source(kind: str) -> AnchorSource | None:
    """The source of ``kind``, or ``None``."""
    return _SOURCES.get(kind)


def all_sources() -> list[AnchorSource]:
    """Every registered source, in registration order."""
    return list(_SOURCES.values())


register_source(
    AnchorSource(
        kind="rfi",
        models_module="app.modules.rfi.models",
        model_name="RFI",
        title_attr="subject",
        number_attr="rfi_number",
        priority_attr="priority",
        status_attr="status",
        closed_statuses=frozenset({"closed", "void", "cancelled"}),
        document_column="anchor_document_id",
        anchor_store="location_anchor",
        record_route=lambda rid: f"/rfi/{_q(rid)}",
    )
)
register_source(
    AnchorSource(
        kind="ncr",
        models_module="app.modules.ncr.models",
        model_name="NCR",
        title_attr="title",
        number_attr="ncr_number",
        priority_attr="severity",
        status_attr="status",
        closed_statuses=frozenset({"closed", "void"}),
        document_column="anchor_document_id",
        anchor_store="location_anchor",
        record_route=lambda rid: f"/ncr?highlight={_q(rid)}",
    )
)
register_source(
    AnchorSource(
        kind="interface",
        models_module="app.modules.interface_management.models",
        model_name="InterfaceRecord",
        title_attr="title",
        number_attr="reference",
        priority_attr="priority",
        status_attr="status",
        closed_statuses=frozenset({"closed"}),
        document_column="anchor_document_id",
        anchor_store="location_anchor",
        record_route=lambda rid: f"/interface-management?highlight={_q(rid)}",
    )
)
register_source(
    AnchorSource(
        kind="punch",
        models_module="app.modules.punchlist.models",
        model_name="PunchItem",
        title_attr="title",
        number_attr=None,
        priority_attr="priority",
        status_attr="status",
        closed_statuses=frozenset({"verified", "closed"}),
        document_column="document_id",
        anchor_store="location_anchor",
        record_route=lambda rid: f"/punchlist?highlight={_q(rid)}",
    )
)
register_source(
    AnchorSource(
        kind="inspection",
        models_module="app.modules.inspections.models",
        model_name="QualityInspection",
        title_attr="title",
        number_attr="inspection_number",
        priority_attr=None,
        status_attr="status",
        closed_statuses=frozenset({"completed", "cancelled", "closed"}),
        document_column="anchor_document_id",
        anchor_store="location_anchor",
        record_route=lambda rid: f"/inspections?highlight={_q(rid)}",
    )
)
register_source(
    AnchorSource(
        kind="task",
        models_module="app.modules.tasks.models",
        model_name="Task",
        title_attr="title",
        number_attr=None,
        priority_attr="priority",
        status_attr="status",
        closed_statuses=frozenset({"completed", "cancelled", "closed"}),
        document_column="anchor_document_id",
        anchor_store="location_anchor",
        record_route=lambda rid: f"/tasks?id={_q(rid)}",
    )
)
register_source(
    AnchorSource(
        kind="bcf",
        models_module="app.modules.bcf.models",
        model_name="BCFTopic",
        title_attr="title",
        number_attr="topic_index",
        priority_attr="priority",
        status_attr="topic_status",
        closed_statuses=frozenset({"closed", "done", "completed", "resolved"}),
        document_column=None,
        anchor_store="metadata:location_anchor",
        record_route=lambda rid: f"/bcf?topic={_q(rid)}",
    )
)
