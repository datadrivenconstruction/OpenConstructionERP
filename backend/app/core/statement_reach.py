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
from sqlalchemy.orm import ColumnProperty, Mapper, RelationshipProperty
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

# Mapper -> (every entity that was looked at with its ``attrs`` collection, tables or ``None``).
# SQLAlchemy builds a new ``attrs`` whenever a property or a subclass is added, so an answer
# counts only while each of these entities still has the very collection it was read from.
_reachable: dict[Mapper[Any], tuple[dict[Mapper[Any], Any], frozenset[str] | None]] = {}


@lru_cache(maxsize=512)
def _is_stock_sql(cls: type) -> bool:
    """True when nothing in the class comes from outside SQLAlchemy, so no part of it is hidden."""
    known = ("sqlalchemy", "builtins", "typing", "typing_extensions")
    return all(base.__module__.partition(".")[0] in known for base in cls.__mro__)


def _has_plain_type(node: Any) -> bool:
    """False when the type wraps the value in SQL of its own."""
    type_ = getattr(node, "type", None)
    return type_ is None or not (type_._has_column_expression or type_._has_bind_expression)


def _reads(node: Any) -> tuple[list[str], list[Any]] | None:
    """The tables and the entities one expression names itself, or ``None`` when it is not a known one."""
    if not _is_stock_sql(type(node)):
        return None
    notes = node._annotations
    if "bundle" in notes:
        return None
    entities = [notes[key] for key in ("parententity", "parentmapper") if notes.get(key) is not None]
    if isinstance(node, Table):
        return [node.name], entities
    if isinstance(node, Column):
        return ([node.table.name], entities) if isinstance(node.table, Table) and _has_plain_type(node) else None
    if isinstance(node, elements.ColumnClause):
        # ``count(*)`` is the one literal column that names nothing.
        return ([], entities) if node.is_literal and node.name == "*" and node.table is None else None
    return ([], entities) if isinstance(node, _TRANSPARENT) and _has_plain_type(node) else None


def _is_ready(mapper: Any) -> bool:
    """False for an alias, and while mappers waiting to be configured may still add a relationship."""
    return isinstance(mapper, Mapper) and not mapper.registry._new_mappers


def _is_one_table(mapper: Mapper[Any]) -> bool:
    return (
        isinstance(mapper.local_table, Table)
        and mapper.persist_selectable is mapper.local_table
        and mapper.inherits is None
        and mapper.with_polymorphic is None
        and mapper.polymorphic_on is None
        and len(list(mapper.self_and_descendants)) == 1
    )


def _is_own_column(prop: Any, table: Table) -> bool:
    return (
        isinstance(prop, ColumnProperty)
        and len(prop.columns) == 1
        and isinstance(prop.columns[0], Column)
        and prop.columns[0].table is table
        and _has_plain_type(prop.columns[0])
    )


def _relationship_reads(prop: Any) -> tuple[list[str], list[Any]] | None:
    """What loading a relationship reads: its target, its secondary table, its conditions and its order."""
    if not isinstance(prop, RelationshipProperty) or not _is_stock_sql(type(prop)):
        return None
    if prop.secondary is not None and not isinstance(prop.secondary, Table):
        return None
    names = [] if prop.secondary is None else [prop.secondary.name]
    entities = [prop.entity]
    for clause in (prop.primaryjoin, prop.secondaryjoin, *(prop.order_by or ())):
        for node in iterate(clause):
            reads = _reads(node)
            if reads is None:
                return None
            names += reads[0]
            entities += reads[1]
    return names, entities


def _reachable_tables(mapper: Any) -> frozenset[str] | None:
    """Every table that loading the entity can lead to, or ``None`` when that is not known.

    All relationships are followed to the end, whatever their loading strategy: an
    eager one is part of the statement, and a lazy one inherits the options of the
    statement that loaded the object, so a filter left out here would be missing there.
    """
    if not _is_ready(mapper):
        return None
    known = _reachable.get(mapper)
    if known is not None and all(_is_ready(seen) and seen.attrs is attrs for seen, attrs in known[0].items()):
        return known[1]
    looked_at: dict[Mapper[Any], Any] = {}
    names: set[str] = set()
    waiting: list[Any] = [mapper]
    while waiting:
        entity = waiting.pop()
        if not _is_ready(entity):
            return None
        if entity in looked_at:
            continue
        looked_at[entity] = entity.attrs
        reads: tuple[list[str], list[Any]] | None = ([], [])
        if not _is_one_table(entity):
            reads = None
        else:
            names.add(entity.local_table.name)
            for prop in looked_at[entity]:
                if _is_own_column(prop, entity.local_table):
                    continue
                reads = _relationship_reads(prop)
                if reads is None:
                    break
                names.update(reads[0])
                waiting += reads[1]
        if reads is None:
            _reachable[mapper] = (looked_at, None)
            return None
    _reachable[mapper] = (looked_at, frozenset(names))
    return _reachable[mapper][1]


def _is_harmless_entity(entity: Any, tables: Set[str], proven: set[Any]) -> bool:
    """``proven`` holds the entities this statement was already cleared for."""
    if entity not in proven:
        reachable = _reachable_tables(entity)
        if reachable is None or not reachable.isdisjoint(tables):
            return False
        proven.add(entity)
    return True


def _is_harmless(node: Any, tables: Set[str], proven: set[Any]) -> bool:
    """True when this one node of a statement is known and leads to none of ``tables``."""
    reads = _reads(node)
    return (
        reads is not None
        and tables.isdisjoint(reads[0])
        and all(_is_harmless_entity(entity, tables, proven) for entity in reads[1])
    )


def cannot_reach(statement: Any, tables: Set[str]) -> bool:
    """True only when ``statement`` is proven unable to read any of ``tables``.

    An allow list, not a search for the tables: a single flat ``SELECT`` without
    options, made only of known expressions, over entities whose relationships lead
    to none of the tables. Anything else, and any error while looking, answers ``False``.
    """
    try:
        if type(statement) is not Select or any(getattr(statement, part) for part in _UNPROVEN_PARTS):
            return False
        proven: set[Any] = set()
        if not _is_harmless_entity(statement._propagate_attrs.get("plugin_subject"), tables, proven):
            return False
        # A join along a relationship is stored as an attribute, not as SQL.
        for *parts, _flags in statement._setup_joins:
            if not all(part is None or isinstance(part, elements.ClauseElement) for part in parts):
                return False
        return all(node is statement or _is_harmless(node, tables, proven) for node in iterate(statement))
    except Exception:  # noqa: BLE001 - not understood means not proven
        return False
