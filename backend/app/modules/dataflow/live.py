# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Live numbers per declared path: one aggregate query each, cached briefly.

Every query is scoped to one project: through the entity's own ``project_id``
or one foreign-key hop to a parent that has it. An entity that can be scoped
neither way returns no number rather than a cross-tenant one. Paths marked
``scope="global"`` count shared reference data (cost catalogues, statutory
regimes) that has no project by design.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    DateTime,
    Float,
    Integer,
    Numeric,
    String,
    Text,
    cast,
    func,
    literal_column,
    null,
    select,
    text,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.data_paths import Count, DataPath, Entity, Latest, Stale, Sum, Where
from app.core.db_types import MoneyType
from app.modules.dataflow.graph import Graph, ModelInfo, Ref, resolve_ref

logger = logging.getLogger(__name__)

STATEMENT_TIMEOUT_MS = 500
# One round trip answers this many aggregates; each keeps its own share of the timeout.
BATCH_SIZE = 40
BATCH_TIMEOUT_CAP_MS = 5000
# Why a number is unknown by design: the records (users, price indexes) belong to no project.
NOT_PER_PROJECT = "not_per_project"


class TTLCache:
    """Small in-process LRU with a TTL; no Redis, PostgreSQL stays the only dependency."""

    def __init__(self, max_entries: int = 512, ttl_seconds: float = 60.0) -> None:
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds
        self._entries: OrderedDict[tuple[Any, ...], tuple[float, Any]] = OrderedDict()

    def get(self, key: tuple[Any, ...], ttl: float | None = None) -> Any | None:
        hit = self._entries.get(key)
        if hit is None:
            return None
        if time.monotonic() - hit[0] >= (self.ttl_seconds if ttl is None else ttl):
            self._entries.pop(key, None)
            return None
        self._entries.move_to_end(key)
        return hit[1]

    def put(self, key: tuple[Any, ...], value: Any) -> None:
        self._entries[key] = (time.monotonic(), value)
        self._entries.move_to_end(key)
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)

    def drop_module(self, module: str) -> None:
        """Invalidate every entry that involves ``module`` (keys carry the module names)."""
        for key in [k for k in self._entries if module in k]:
            self._entries.pop(key, None)

    def clear(self) -> None:
        self._entries.clear()


path_cache = TTLCache()


def _project_scope(info: ModelInfo, graph: Graph, depth: int = 3) -> list[tuple[Any, Any]] | None:
    """Join chain (target, on-clause) up to ``depth`` FK hops to an ancestor with project_id."""
    by_table = {m.cls.__table__.name: m for mods in graph.models.values() for m in mods if hasattr(m.cls, "__table__")}

    def walk(current: ModelInfo, left: int, seen: set[Any]) -> list[tuple[Any, Any]] | None:
        table = getattr(current.cls, "__table__", None)
        if table is None or left == 0:
            return None
        fks = sorted(table.foreign_keys, key=lambda f: f.parent.name)
        parents = [(fk, by_table.get(fk.column.table.name)) for fk in fks]
        parents = [(fk, p) for fk, p in parents if p is not None and p.cls not in seen and p.module != "oe_users"]
        for fk, parent in parents:
            if parent.has_project_id():
                return [(parent.cls, current.cls.__table__.c[fk.parent.name] == parent.cls.__table__.c[fk.column.name])]
        for fk, parent in parents:
            rest = walk(parent, left - 1, seen | {parent.cls})
            if rest is not None:
                on = current.cls.__table__.c[fk.parent.name] == parent.cls.__table__.c[fk.column.name]
                return [(parent.cls, on), *rest]
        return None

    return walk(info, depth, {info.cls})


def _apply_where(stmt: Any, cls: Any, where: tuple[Where, ...]) -> Any:
    for cond in where:
        col = getattr(cls, cond.field)
        values = cond.value if isinstance(cond.value, tuple) else (cond.value,)
        if cond.op == "eq":
            stmt = stmt.where(col == cond.value)
        elif cond.op == "ne":
            stmt = stmt.where((col != cond.value) | col.is_(None))
        elif cond.op == "in":
            stmt = stmt.where(col.in_(values))
        elif cond.op == "not_in":
            stmt = stmt.where(col.notin_(values))
        elif cond.op == "not_null":
            stmt = stmt.where(col.isnot(None))
        elif cond.op == "is_null":
            stmt = stmt.where(col.is_(None))
    return stmt


def _link_condition(ref: Ref) -> Any:
    col = getattr(ref.model.cls, ref.attr)
    if ref.json_key:
        node = col
        for key in ref.json_key.split("."):
            node = node[key]
        return node.as_string().isnot(None)
    return col.isnot(None)


def _measure_expr(cls: Any, measure: Any) -> Any:
    if isinstance(measure, Sum):
        col = getattr(cls, measure.field)
        # MoneyType declares a string impl but is NUMERIC in the database: casting it again fails there.
        if isinstance(col.type, MoneyType):
            return func.sum(col)
        # Other TypeDecorators report their storage type through ``impl``.
        if isinstance(getattr(col.type, "impl", col.type), Numeric | Integer | Float) or isinstance(
            col.type, Numeric | Integer | Float
        ):
            return func.sum(col)
        # Money is often stored as a decimal string; '' must not break the cast.
        return func.sum(cast(func.nullif(col, ""), Numeric))
    if isinstance(measure, Latest):
        return func.max(getattr(cls, measure.field))
    return None


def _id_equals(col: Any, value: uuid.UUID) -> Any:
    """``col == value``, as text when the column stores ids as strings (PostgreSQL will not compare varchar to uuid)."""
    return col == (str(value) if isinstance(getattr(col.type, "impl", col.type), String) else value)


def build_statement(
    graph: Graph,
    info: ModelInfo,
    project_id: uuid.UUID | None,
    measure: Any,
    where: tuple[Where, ...] = (),
    link: Ref | None = None,
    scope: str = "project",
) -> Any | None:
    """count(*), measure, max(updated_at) on ``info`` for one project; None when it cannot be scoped."""
    cls = info.cls
    cols = [func.count()]
    extra = _measure_expr(cls, measure)
    cols.append(extra if extra is not None else null())
    cols.append(func.max(cls.updated_at) if "updated_at" in info.attr_keys() else null())
    stmt = select(*cols).select_from(cls)
    if scope == "global":
        pass
    elif project_id is None:
        return None
    elif info.has_project_id():
        stmt = stmt.where(_id_equals(cls.project_id, project_id))
    else:
        chain = _project_scope(info, graph)
        if chain is None:
            return None
        for parent, condition in chain:
            stmt = stmt.join(parent, condition)
        stmt = stmt.where(_id_equals(chain[-1][0].project_id, project_id))
    if link is not None and link.model.cls is cls:
        stmt = stmt.where(_link_condition(link))
    return _apply_where(stmt, cls, where)


async def _set_timeout(session: AsyncSession, ms: int = STATEMENT_TIMEOUT_MS) -> None:
    if _is_postgres(session):
        await session.execute(text(f"SET LOCAL statement_timeout = {int(ms)}"))


def _is_postgres(session: AsyncSession) -> bool:
    return session.bind is not None and session.bind.dialect.name == "postgresql"


def _num(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


async def _recover(session: AsyncSession) -> None:
    """Make the session usable again after a failed measure.

    A failed or cancelled statement leaves the transaction aborted; this request only reads,
    so rolling back and re-applying the timeout loses nothing.
    """
    try:
        await session.execute(text("SELECT 1"))
        return
    except Exception:
        pass
    await session.rollback()
    await prepare(session)


def _ok(count: Any, value: Any, latest: Any) -> dict[str, Any]:
    return {"count": int(count or 0), "value": _num(value), "latest_at": _iso(latest), "state": "ok"}


async def run_measure(session: AsyncSession, stmt: Any) -> dict[str, Any]:
    """Execute one aggregate; failure or timeout reads as ``unknown``.

    No savepoint per statement: it tripled the round trips of a map on a fresh install,
    and a failure is repaired by ``_recover`` instead.
    """
    try:
        row = (await session.execute(stmt)).one()
    except Exception as exc:
        logger.info("dataflow: path measure unavailable: %s: %s", type(exc).__name__, str(exc).splitlines()[:1])
        await _recover(session)
        return {"state": "unknown"}
    return _ok(row[0], row[1], row[2])


@dataclass(frozen=True)
class Plan:
    """One measure ready to run: a statement, or an answer already known without a query."""

    stmt: Any | None
    answer: dict[str, Any] | None = None
    value_is_time: bool = False
    latest_is_time: bool = False


def failed(raw: dict[str, Any] | None) -> bool:
    """Whether a number that exists for the project could not be read this time."""
    return raw is not None and raw.get("state") == "unknown" and raw.get("reason") != NOT_PER_PROJECT


def _is_time(col: Any) -> bool:
    return isinstance(getattr(col.type, "impl", col.type), DateTime)


def _plan(stmt: Any | None, cls: Any, measure: Any, project_id: uuid.UUID | None) -> Plan:
    if stmt is None:
        return Plan(None, {"state": "ok"} if project_id is None else {"state": "unknown", "reason": NOT_PER_PROJECT})
    value_is_time = isinstance(measure, Latest) and _is_time(getattr(cls, measure.field))
    latest_is_time = "updated_at" in cls.__mapper__.column_attrs and _is_time(cls.updated_at)
    return Plan(stmt, None, value_is_time, latest_is_time)


def _from_text(raw: str | None, is_time: bool) -> Any:
    """Undo the CAST(.. AS TEXT) a batched aggregate goes through."""
    if raw is None or not is_time:
        return raw
    parsed = datetime.fromisoformat(raw)
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed


def _tagged(stmt: Any, tag: int) -> Any:
    count, value, latest = stmt.selected_columns
    return stmt.with_only_columns(
        literal_column(str(tag), Integer).label("k"),
        count.label("c"),
        cast(value, Text).label("v"),
        cast(latest, Text).label("l"),
    )


async def measure_batch(session: AsyncSession, plans: list[Plan]) -> list[dict[str, Any]]:
    """Answer many plans in one round trip per ``BATCH_SIZE`` (PostgreSQL), one by one elsewhere.

    A statement that fails takes its whole batch down, so a failed batch is halved and re-run until the
    failing measure stands alone: it reads ``unknown`` exactly as it always did, the rest stay exact.
    """
    out: list[dict[str, Any]] = [p.answer or {"state": "unknown"} for p in plans]
    pending = [(i, p) for i, p in enumerate(plans) if p.stmt is not None]
    if len(pending) > 1 and _is_postgres(session):
        for start in range(0, len(pending), BATCH_SIZE):
            await _run_chunk(session, pending[start : start + BATCH_SIZE], out)
        return out
    if pending:
        await prepare(session)
    for i, p in pending:
        out[i] = await run_measure(session, p.stmt)
    return out


async def _run_chunk(session: AsyncSession, chunk: list[tuple[int, Plan]], out: list[dict[str, Any]]) -> None:
    if len(chunk) == 1:
        await prepare(session)
        out[chunk[0][0]] = await run_measure(session, chunk[0][1].stmt)
        return
    union = union_all(*(_tagged(p.stmt, n) for n, (_i, p) in enumerate(chunk)))
    try:
        await _set_timeout(session, min(STATEMENT_TIMEOUT_MS * len(chunk), BATCH_TIMEOUT_CAP_MS))
        rows = (await session.execute(union)).all()
    except Exception as exc:
        logger.info("dataflow: batch measure unavailable: %s: %s", type(exc).__name__, str(exc).splitlines()[:1])
        await _recover(session)
        half = len(chunk) // 2
        await _run_chunk(session, chunk[:half], out)
        await _run_chunk(session, chunk[half:], out)
        return
    for tag, count, value, latest in rows:
        i, plan = chunk[tag]
        out[i] = _ok(count, _from_text(value, plan.value_is_time), _from_text(latest, plan.latest_is_time))


def _parse_stamp(raw: Any) -> datetime | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=UTC)
    try:
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


async def stale_count(
    session: AsyncSession, graph: Graph, module: str, rule: Stale, project_id: uuid.UUID
) -> int | None:
    """Source rows changed after the newest copy stamp in the project; None = cannot tell."""
    source = resolve_ref(rule.source, (module,), graph.models)
    copy = resolve_ref(rule.copy, (module,), graph.models)
    if isinstance(source, str) or isinstance(copy, str):
        return None
    copy_col = getattr(copy.model.cls, copy.attr)
    if copy.json_key:
        for key in copy.json_key.split("."):
            copy_col = copy_col[key]
        copy_col = copy_col.as_string()
    copy_stmt = build_statement(graph, copy.model, project_id, Count())
    if copy_stmt is None:
        return None
    stamp_stmt = copy_stmt.with_only_columns(func.max(copy_col))
    try:
        async with session.begin_nested():
            stamp = _parse_stamp((await session.execute(stamp_stmt)).scalar())
            if stamp is None:
                return 0
            src_stmt = build_statement(graph, source.model, project_id, Count())
            if src_stmt is None:
                return None
            src_col = getattr(source.model.cls, source.attr)
            src_stmt = src_stmt.with_only_columns(func.count()).where(src_col > stamp)
            return int((await session.execute(src_stmt)).scalar() or 0)
    except Exception as exc:
        logger.info("dataflow: stale rule unavailable: %s", type(exc).__name__)
        await _recover(session)
        return None


def path_id(direction: str, path: DataPath) -> str:
    return f"{direction}:{path.module}:{path.entity}:{path.via}"


def entity_id(entity: Entity) -> str:
    return f"entity:{entity.model}"


def plan_path(graph: Graph, module: str, path: DataPath, project_id: uuid.UUID | None) -> Plan:
    """Plan the live numbers of one declared path (no permission or install check here)."""
    info_ref = resolve_ref(f"{path.entity}.id", (path.module, module), graph.models)
    if isinstance(info_ref, str):
        return Plan(None, {"state": "broken", "reason": "model_missing"})
    link = resolve_ref(path.via, (path.module, module), graph.models)
    link_ref = None if isinstance(link, str) else link
    stmt = build_statement(graph, info_ref.model, project_id, path.measure, path.where, link_ref, path.scope)
    return _plan(stmt, info_ref.model.cls, path.measure, project_id)


def plan_entity(graph: Graph, module: str, entity: Entity, project_id: uuid.UUID | None) -> Plan:
    """Plan the live numbers of one centre-card entity."""
    ref = resolve_ref(f"{entity.model}.id", (module,), graph.models)
    if isinstance(ref, str):
        return Plan(None, {"state": "broken", "reason": "model_missing"})
    stmt = build_statement(graph, ref.model, project_id, entity.measure, entity.where, scope=entity.scope)
    return _plan(stmt, ref.model.cls, entity.measure, project_id)


async def measure_path(
    session: AsyncSession, graph: Graph, module: str, path: DataPath, project_id: uuid.UUID | None
) -> dict[str, Any]:
    return (await measure_batch(session, [plan_path(graph, module, path, project_id)]))[0]


async def measure_entity(
    session: AsyncSession, graph: Graph, module: str, entity: Entity, project_id: uuid.UUID | None
) -> dict[str, Any]:
    return (await measure_batch(session, [plan_entity(graph, module, entity, project_id)]))[0]


async def prepare(session: AsyncSession) -> None:
    """Per-request setup: statement timeout on PostgreSQL."""
    try:
        await _set_timeout(session)
    except Exception:
        logger.debug("dataflow: statement_timeout not set", exc_info=True)


def is_recent(latest_at: str | None, days: int = 7) -> bool:
    stamp = _parse_stamp(latest_at)
    return stamp is not None and (datetime.now(UTC) - stamp).days < days
