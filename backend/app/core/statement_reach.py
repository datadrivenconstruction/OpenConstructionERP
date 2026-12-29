# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Which tables an ORM ``SELECT`` can read, for hooks that add a filter to every query.

Adding a loader criterion is not free, and most statements never touch the
entity it is about. A hook may leave its filter out when :func:`cannot_reach`
says so, and only then: the answer is a proof, and doubt means the filter stays.
"""

from __future__ import annotations

from collections.abc import Set
from functools import lru_cache
from typing import Any, Final

from sqlalchemy import Column, Table
from sqlalchemy.orm import ColumnProperty, Mapper
from sqlalchemy.sql import Select, elements
from sqlalchemy.sql.functions import Function
from sqlalchemy.sql.visitors import iterate

# The only expressions a statement may contain and still be proven. Everything
# they hold is a child node, so the walk sees it; any nested SELECT is not on the list.
_TRANSPARENT: Final = (
    elements.BinaryExpression,
    elements.BindParameter,
    elements.Cast,
    elements.ClauseList,
    elements.ExpressionClauseList,
    elements.False_,
    elements.Grouping,
    elements.Label,
    elements.Null,
    elements.True_,
    elements.TypeClause,
    elements.UnaryExpression,
    elements._label_reference,
    Function,
)

# Statement parts that are rare or not fully visible to the walk: present means "not proven".
_UNPROVEN_PARTS: Final = (
    "_with_options",
    "_with_context_options",
    "_memoized_select_entities",
    "_independent_ctes",
    "_prefixes",
    "_suffixes",
    "_hints",
    "_statement_hints",
    "_correlate",
    "_correlate_except",
    "_for_update_arg",
)

# Mapper -> (its ``attrs`` collection, answer). SQLAlchemy builds a new ``attrs`` whenever a
# property or a subclass is added, so an answer counts only for the very collection it was read from.
_simple_mappers: dict[Mapper[Any], tuple[Any, bool]] = {}


@lru_cache(maxsize=512)
def _is_stock_sql(cls: type) -> bool:
    """True when nothing in the class comes from outside SQLAlchemy, so no part of it is hidden."""
    known = ("sqlalchemy", "builtins", "typing", "typing_extensions")
    return all(base.__module__.partition(".")[0] in known for base in cls.__mro__)


def _has_plain_type(node: Any) -> bool:
    """False when the type wraps the value in SQL of its own."""
    type_ = getattr(node, "type", None)
    return type_ is None or not (type_._has_column_expression or type_._has_bind_expression)


def _is_simple_mapper(mapper: Any) -> bool:
    """True for an entity that is one table of plain columns: no relationship, no inheritance.

    Loading it reads that table and no other, neither in the same statement nor later.
    """
    if not isinstance(mapper, Mapper) or mapper.registry._new_mappers:
        # Mappers waiting to be configured may still add a relationship to this one.
        return False
    attrs = mapper.attrs
    known = _simple_mappers.get(mapper)
    if known is not None and known[0] is attrs:
        return known[1]
    table = mapper.local_table
    simple = (
        isinstance(table, Table)
        and mapper.persist_selectable is table
        and mapper.inherits is None
        and mapper.with_polymorphic is None
        and mapper.polymorphic_on is None
        and len(list(mapper.self_and_descendants)) == 1
        and all(
            isinstance(prop, ColumnProperty)
            and len(prop.columns) == 1
            and isinstance(prop.columns[0], Column)
            and prop.columns[0].table is table
            and _has_plain_type(prop.columns[0])
            for prop in attrs
        )
    )
    _simple_mappers[mapper] = (attrs, simple)
    return simple


def _is_simple_entity(entity: Any, tables: Set[str]) -> bool:
    return _is_simple_mapper(entity) and entity.local_table.name not in tables


def _is_harmless(node: Any, tables: Set[str]) -> bool:
    """True when this one node of a statement is known and names none of ``tables``."""
    if not _is_stock_sql(type(node)):
        return False
    notes = node._annotations
    if "bundle" in notes:
        return False
    for key in ("parententity", "parentmapper"):
        entity = notes.get(key)
        if entity is not None and not _is_simple_entity(entity, tables):
            return False
    if isinstance(node, Table):
        return node.name not in tables
    if isinstance(node, Column):
        return isinstance(node.table, Table) and node.table.name not in tables and _has_plain_type(node)
    if isinstance(node, elements.ColumnClause):
        # ``count(*)`` is the one literal column that names nothing.
        return bool(node.is_literal) and node.name == "*" and node.table is None
    return isinstance(node, _TRANSPARENT) and _has_plain_type(node)


def cannot_reach(statement: Any, tables: Set[str]) -> bool:
    """True only when ``statement`` is proven unable to read any of ``tables``.

    An allow list, not a search for the tables: a single flat ``SELECT`` over
    simple entities, made only of known expressions. Anything else, and any
    error while looking, answers ``False``.
    """
    try:
        if type(statement) is not Select or any(getattr(statement, part) for part in _UNPROVEN_PARTS):
            return False
        if not _is_simple_entity(statement._propagate_attrs.get("plugin_subject"), tables):
            return False
        # A join along a relationship is stored as an attribute, not as SQL.
        for *parts, _flags in statement._setup_joins:
            if not all(part is None or isinstance(part, elements.ClauseElement) for part in parts):
                return False
        return all(node is statement or _is_harmless(node, tables) for node in iterate(statement))
    except Exception:  # noqa: BLE001 - not understood means not proven
        return False
