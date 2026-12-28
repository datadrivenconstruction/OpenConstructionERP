# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""SQL twins of the row predicates that decide what a bill total adds up.

A section row may store the subtotal of its children in ``total``, so a plain
``SUM(Position.total)`` counts that money twice. Aggregates filter with these.
"""

from __future__ import annotations

from sqlalchemy import and_, func, not_
from sqlalchemy.sql.elements import ColumnElement

from app.core.sql_numeric import numeric_value
from app.modules.boq.gaeb_common import PROVIS_WITHOUT_TOTAL
from app.modules.boq.models import Position


def section_row_clause() -> ColumnElement[bool]:
    """SQL twin of ``budget_basis.is_section_row``."""
    return and_(
        func.lower(func.coalesce(func.trim(Position.unit), "")).in_(("", "section")),
        func.coalesce(numeric_value(Position.quantity), 0) == 0,
        func.coalesce(numeric_value(Position.unit_rate), 0) == 0,
    )


def in_bill_total_clause() -> ColumnElement[bool]:
    """SQL twin of ``not gaeb_common.is_excluded_from_total``."""
    provis = func.lower(func.trim(func.coalesce(Position.metadata_["gaeb_provis"].as_string(), "")))
    return provis != PROVIS_WITHOUT_TOTAL.lower()


def priced_leaf_clause() -> ColumnElement[bool]:
    """SQL twin of ``budget_basis.is_priced_leaf``: the rows whose totals add up to the bill."""
    return and_(not_(section_row_clause()), in_bill_total_clause())
