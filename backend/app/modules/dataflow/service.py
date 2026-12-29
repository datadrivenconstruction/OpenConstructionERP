# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Dataflow service: per-project counts, data paths per module and the platform map.

Callers check project access first (``verify_project_access``); this layer adds
the per-path read-permission mask, the market-profile filter and the cache.
Raw numbers are cached per (project, module); masking runs after the cache, so
one user's permissions never leak into another user's response.
"""

from __future__ import annotations

import importlib
import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.data_paths import DataPath, Importance, Latest, Sum
from app.modules.dataflow import applicability, live
from app.modules.dataflow.graph import Graph, module_dir
from app.modules.dataflow.phases import PHASES, phase_of
from app.modules.dataflow.registry import REGISTRY, CounterSpec
from app.modules.dataflow.schemas import (
    EdgeOut,
    EntityOut,
    HealthItem,
    Live,
    MapModule,
    ModuleCounts,
    ModulePaths,
    ObjectCount,
    ParamOut,
    PathOut,
    PlatformMap,
    ProjectCounts,
    StaleOut,
    UncheckedItem,
)

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 60.0
counts_cache = live.TTLCache(max_entries=512, ttl_seconds=CACHE_TTL_SECONDS)

Reader = Callable[[str], bool]
"""``reader(module_name)`` -> may the caller read that module's records."""


def clear_cache() -> None:
    """Drop all cached results (tests, admin tools)."""
    counts_cache.clear()
    live.path_cache.clear()


# ── Project data map counters ──────────────────────────────────────────────


def _load(path: str) -> Any:
    module_path, _, cls = path.partition(":")
    return getattr(importlib.import_module(module_path), cls)


def _count_stmt(spec: CounterSpec, project_id: uuid.UUID) -> Any:
    model = _load(spec.model)
    if spec.via_model:
        parent = _load(spec.via_model)
        return (
            select(func.count())
            .select_from(model)
            .join(parent, getattr(model, spec.via_fk or "") == parent.id)
            .where(parent.project_id == project_id)
        )
    return select(func.count()).select_from(model).where(getattr(model, spec.fk) == project_id)


def _module_disabled(module: str) -> bool:
    try:
        from app.core.module_loader import module_loader

        return f"oe_{module}" in getattr(module_loader, "_disabled", ())
    except Exception:
        return False


async def _count_module(
    session: AsyncSession,
    module: str,
    specs: list[CounterSpec],
    project_id: uuid.UUID,
) -> ModuleCounts:
    if _module_disabled(module):
        return ModuleCounts(module=module, installed=False, reason="disabled")
    objects: list[ObjectCount] = []
    try:
        # Savepoint: a missing table must not poison the shared transaction.
        async with session.begin_nested():
            for spec in specs:
                value = (await session.execute(_count_stmt(spec, project_id))).scalar_one()
                objects.append(ObjectCount(object=spec.object, count=int(value)))
    except (ImportError, AttributeError):
        return ModuleCounts(module=module, installed=False, reason="not_available")
    except Exception as exc:
        logger.warning("dataflow: counters for %s unavailable: %s", module, type(exc).__name__)
        return ModuleCounts(module=module, installed=False, reason="query_failed")
    return ModuleCounts(module=module, installed=True, objects=objects)


async def get_project_counts(
    session: AsyncSession,
    project_id: uuid.UUID,
    tenant_key: str = "",
) -> ProjectCounts:
    """Return counts per module for a project. The caller must check access first."""
    key = ("counts", tenant_key, project_id)
    hit = counts_cache.get(key, ttl=CACHE_TTL_SECONDS)
    if hit is not None:
        return hit
    modules = [await _count_module(session, m, specs, project_id) for m, specs in REGISTRY.items()]
    result = ProjectCounts(project_id=project_id, generated_at=datetime.now(UTC), modules=modules)
    counts_cache.put(key, result)
    return result


# ── Data paths per module ──────────────────────────────────────────────────


def _measure_name(measure: Any) -> tuple[str, str | None]:
    if isinstance(measure, Sum):
        return "sum", measure.field
    if isinstance(measure, Latest):
        return "latest", measure.field
    return "count", None


def _route(template: str, project_id: uuid.UUID | None) -> str:
    if not template:
        return ""
    return template.replace("{project}", str(project_id) if project_id else "")


async def _raw_modules(
    session: AsyncSession, graph: Graph, modules: list[str], project_id: uuid.UUID | None
) -> dict[str, dict[str, dict[str, Any]]]:
    """Live numbers for every entity, path and stale rule of each module (cached, unmasked).

    The aggregates of all modules that miss the cache travel together, so a whole map costs a few
    round trips instead of one (and a savepoint) per path.
    """
    result: dict[str, dict[str, dict[str, Any]]] = {}
    todo: list[tuple[str, dict[str, dict[str, Any]], list[str]]] = []
    plans: list[live.Plan] = []
    for module in modules:
        hit = live.path_cache.get(("paths", project_id, module))
        decl = graph.declaration(module)
        if hit is not None:
            result[module] = hit
            continue
        out: dict[str, dict[str, Any]] = {}
        result[module] = out
        if decl is None:
            continue
        mine: list[str] = []
        for ent in decl.entities:
            mine.append(live.entity_id(ent))
            plans.append(live.plan_entity(graph, module, ent, project_id))
        for direction, path in decl.paths()[: decl.MAX_PATHS]:
            pid = live.path_id(direction, path)
            if path.module not in graph.loaded:
                out[pid] = {"state": "not_installed"}
                continue
            mine.append(pid)
            plans.append(live.plan_path(graph, module, path, project_id))
        todo.append((module, out, mine))
    answers = iter(await live.measure_batch(session, plans))
    if project_id is not None and any(graph.declaration(m).stale for m, _o, _k in todo):
        await live.prepare(session)
    for module, out, mine in todo:
        for key in mine:
            out[key] = next(answers)
        decl = graph.declaration(module)
        if project_id is not None and decl is not None:
            for idx, rule in enumerate(decl.stale):
                out[f"stale:{idx}"] = {"count": await live.stale_count(session, graph, module, rule, project_id)}
    if project_id is not None:
        await _add_needs(session, graph, [(module, out) for module, out, _mine in todo], project_id)
    for module, out, _mine in todo:
        live.path_cache.put(("paths", project_id, module), out)
    return result


async def _add_needs(
    session: AsyncSession,
    graph: Graph,
    modules: list[tuple[str, dict[str, dict[str, Any]]]],
    project_id: uuid.UUID,
) -> None:
    """Put the need of every path that has a rule next to its numbers, for modules that hold records.

    Both modules of a link declare it, so an answer is read once. A rule that cannot be read says so.
    """
    answers: dict[str, dict[str, Any]] = {}
    for module, out in modules:
        decl = graph.declaration(module)
        # A count that could not be read is not a zero: only a module known to be empty is left out.
        if decl is None or all((out.get(live.entity_id(e)) or {}).get("count") == 0 for e in decl.entities):
            continue
        for direction, path in decl.paths()[: decl.MAX_PATHS]:
            raw = out.get(live.path_id(direction, path))
            if raw is None or raw.get("state") != "ok" or not applicability.has_rule(path):
                continue
            key = applicability.rule_key(path)
            if key not in answers:
                answers[key] = await _need(session, path, project_id)
            raw.update(answers[key])


async def _need(session: AsyncSession, path: DataPath, project_id: uuid.UUID) -> dict[str, Any]:
    try:
        return await applicability.need_of(session, path, project_id)
    except Exception as exc:
        logger.info("dataflow: need of %s unavailable: %s: %s", path.via, type(exc).__name__, str(exc).splitlines()[:1])
        await live._recover(session)  # noqa: SLF001
        return {"need": applicability.UNKNOWN}


async def _raw_module(
    session: AsyncSession, graph: Graph, module: str, project_id: uuid.UUID | None
) -> dict[str, dict[str, Any]]:
    return (await _raw_modules(session, graph, [module], project_id))[module]


def _live(raw: dict[str, Any] | None, *, readable: bool, project_id: uuid.UUID | None) -> Live:
    if not readable:
        return Live(state="no_access")
    raw = raw or {}
    state = raw.get("state", "ok")
    data = Live(
        count=raw.get("count") if project_id is not None or raw.get("count") is not None else None,
        value=raw.get("value"),
        latest_at=raw.get("latest_at"),
        state=state,
        reason=raw.get("reason"),
        need=raw.get("need"),
        missing_count=raw.get("missing_count"),
    )
    data.active = live.is_recent(data.latest_at)
    return data


def _path_matches(target: str, path: DataPath) -> bool:
    if ":" in target:
        return target.split(":", 1)[0] == path.module
    parts = target.split(".")
    if parts[0].startswith("oe_"):
        return parts[0] == path.module and len(parts) > 1 and parts[1] == path.entity
    return parts[0] == path.entity


async def module_paths(
    session: AsyncSession,
    graph: Graph,
    module: str,
    project_id: uuid.UUID | None,
    reader: Reader,
    visible: Callable[[str], bool],
) -> ModulePaths:
    """The drawer payload: declared paths with live numbers, plus derived technical links."""
    decl = graph.declaration(module)
    raw = await _raw_module(session, graph, module, project_id) if decl is not None else {}
    own_readable = reader(module)
    result = ModulePaths(
        module=module,
        declared=decl is not None,
        installed=module in graph.loaded,
        why=decl.why if decl else "",
        roles=list(decl.roles) if decl else [],
        phase=phase_of(module, graph.manifests.get(module)),
        project_id=project_id,
        generated_at=datetime.now(UTC),
    )
    declared_pairs: set[tuple[str, str]] = set()
    if decl is not None:
        for ent in decl.entities:
            name, fld = _measure_name(ent.measure)
            result.entities.append(
                EntityOut(
                    id=live.entity_id(ent),
                    model=ent.model,
                    label=ent.label,
                    route=_route(ent.route, project_id),
                    measure=name if not fld else f"{name}:{fld}",
                    live=_live(raw.get(live.entity_id(ent)), readable=own_readable, project_id=project_id),
                )
            )
        for direction, path in decl.paths():
            if not visible(path.module):
                continue
            pid = live.path_id(direction, path)
            source, target = (path.module, module) if direction == "in" else (module, path.module)
            declared_pairs.add((source, target))
            name, fld = _measure_name(path.measure)
            live_item = _live(raw.get(pid), readable=reader(path.module) and own_readable, project_id=project_id)
            result.paths.append(
                PathOut(
                    id=pid,
                    direction=direction,
                    module=path.module,
                    entity=path.entity,
                    via=path.via,
                    label=path.label,
                    measure=name,
                    measure_field=fld,
                    route=_route(path.route, project_id),
                    importance=str(path.importance),
                    breaks=path.breaks,
                    edge=path.edge,
                    live=live_item,
                )
            )
        for param in decl.parameters:
            hits = [live.path_id(d, p) for d, p in decl.paths() if any(_path_matches(t, p) for t in param.drives)]
            result.parameters.append(
                ParamOut(field=param.field, label=param.label, drives=list(param.drives), drives_paths=hits)
            )
        for idx, rule in enumerate(decl.stale):
            target_path = next(
                (p for p in result.paths if p.entity in (rule.copy.split(".")[0], rule.source.split(".")[-2])),
                None,
            )
            count = (raw.get(f"stale:{idx}") or {}).get("count") if own_readable else None
            result.stale.append(
                StaleOut(
                    source=rule.source,
                    copy_field=rule.copy,
                    label=rule.label,
                    path_id=target_path.id if target_path else None,
                    count=count,
                )
            )
            if target_path is not None and count:
                target_path.live.state = "stale" if target_path.live.state == "ok" else target_path.live.state
                target_path.live.stale_count = count
    for edge in graph.edges:
        if module not in (edge.source, edge.target) or edge.kind == "declared":
            continue
        other = edge.target if edge.source == module else edge.source
        if not visible(other) or (edge.source, edge.target) in declared_pairs:
            continue
        result.technical.append(
            EdgeOut(
                source=edge.source,
                target=edge.target,
                kind=edge.kind,
                details=list(edge.details),
                state="ok" if other in graph.loaded else "not_installed",
            )
        )
    result.neighbours = sorted(n for n in graph.neighbours(module, 1) if n != module and visible(n))
    return result


# ── Platform map ───────────────────────────────────────────────────────────


async def platform_map(
    session: AsyncSession,
    graph: Graph,
    project_id: uuid.UUID | None,
    reader: Reader,
    visible: Callable[[str], bool],
) -> PlatformMap:
    """Every visible module, every link; live counts on declared edges for the project."""
    modules: list[MapModule] = []
    edge_counts: dict[tuple[str, str], tuple[int | None, bool, str]] = {}
    unread_pairs: set[tuple[str, str]] = set()
    health: list[HealthItem] = []
    health_pairs: set[tuple[str, str]] = set()
    unchecked: dict[tuple[str, str], UncheckedItem] = {}
    raws: dict[str, dict[str, dict[str, Any]]] = {}
    if project_id is not None:
        wanted = [
            n
            for n in sorted(graph.manifests)
            if visible(n) and graph.declaration(n) is not None and n in graph.loaded and reader(n)
        ]
        raws = await _raw_modules(session, graph, wanted, project_id)
    for name, manifest in sorted(graph.manifests.items()):
        if not visible(name):
            continue
        decl = graph.declaration(name)
        item = MapModule(
            name=name,
            display_name=getattr(manifest, "display_name", name),
            category=getattr(manifest, "category", "core"),
            phase=phase_of(name, manifest),
            declared=decl is not None,
            installed=name in graph.loaded,
            why=decl.why if decl else "",
            roles=list(decl.roles) if decl else [],
        )
        if decl is not None and project_id is not None and item.installed and reader(name):
            raw = raws[name]
            total = 0
            not_counted = any(
                (raw.get(live.entity_id(e)) or {}).get("state") == applicability.UNKNOWN for e in decl.entities
            )
            for ent in decl.entities:
                cnt = (raw.get(live.entity_id(ent)) or {}).get("count")
                if isinstance(cnt, int):
                    item.counts[ent.model] = cnt
                    total += cnt
            # A sum that leaves out an unread entity is a wrong number, not a smaller one.
            unread = any(live.failed(raw.get(live.entity_id(e))) for e in decl.entities)
            item.count = None if unread else total
            if unread:
                item.state = applicability.UNKNOWN
            for direction, path in decl.paths():
                pid = live.path_id(direction, path)
                data = raw.get(pid) or {}
                pair = (path.module, name) if direction == "in" else (name, path.module)
                cnt = data.get("count") if reader(path.module) else None
                prev_count, prev_active, _prev_state = edge_counts.get(pair, (None, False, "ok"))
                state = data.get("state", "ok")
                if live.failed(data) or pair in unread_pairs:
                    unread_pairs.add(pair)
                    cnt, state = None, applicability.UNKNOWN
                elif isinstance(cnt, int):
                    cnt = cnt + (prev_count or 0)
                else:
                    cnt = prev_count
                edge_counts[pair] = (cnt, prev_active or live.is_recent(data.get("latest_at")), state)
                need = data.get("need") if reader(path.module) else None
                # Where a rule knows what the records need, it decides; elsewhere an empty path is the gap.
                gap = need == applicability.MISSING if need else cnt == 0 and total > 0
                unsure = reader(path.module) and (
                    applicability.UNKNOWN in (need, data.get("state"))
                    or (not need and cnt == 0 and total == 0 and not_counted)
                )
                counts = path.importance is Importance.CRITICAL and visible(path.module) and path.module in graph.loaded
                if counts and unsure:
                    unchecked.setdefault(pair, UncheckedItem(path_id=pid, upstream=pair[0], downstream=pair[1]))
                if counts and gap and pair not in health_pairs:
                    # Both ends may declare the same link; one gap is one line.
                    health_pairs.add(pair)
                    health.append(
                        HealthItem(
                            module=name,
                            path_id=pid,
                            source=path.module,
                            label=path.label,
                            importance=str(path.importance),
                            breaks=path.breaks,
                            # "No invoice yet" is only true while there is none at all.
                            missing="" if data.get("count") else path.missing,
                            missing_count=data.get("missing_count") if need else None,
                            upstream=pair[0],
                            downstream=pair[1],
                        )
                    )
        modules.append(item)
    names = {m.name for m in modules}
    edges: list[EdgeOut] = []
    for edge in graph.edges:
        if edge.source not in names or edge.target not in names:
            continue
        cnt, active, state = edge_counts.get((edge.source, edge.target), (None, False, "ok"))
        edges.append(
            EdgeOut(
                source=edge.source,
                target=edge.target,
                kind=edge.kind,
                details=list(edge.details),
                importance=edge.importance,
                label=edge.label,
                count=cnt if edge.kind == "declared" else None,
                active=active if edge.kind == "declared" else False,
                state=state if edge.kind == "declared" else "ok",
            )
        )
    return PlatformMap(
        project_id=project_id,
        modules=modules,
        edges=edges,
        health=health,
        unchecked=[item for pair, item in unchecked.items() if pair not in health_pairs],
        phases=list(PHASES),
        generated_at=datetime.now(UTC),
    )


def invalidate_for_event(event_name: str, graph: Graph | None = None) -> None:
    """Drop cached numbers touched by an event (``boq.position.updated`` -> oe_boq and its readers)."""
    head = event_name.split(".", 1)[0]
    publishers = {f"oe_{head}", f"oe_{head}s", f"oe_{head.rstrip('s')}"}
    affected = set(publishers)
    if graph is not None:
        for edge in graph.edges:
            if edge.kind == "declared" and (edge.source in publishers or edge.target in publishers):
                affected |= {edge.source, edge.target}
    for name in affected:
        live.path_cache.drop_module(name)


__all__ = [
    "CACHE_TTL_SECONDS",
    "clear_cache",
    "get_project_counts",
    "invalidate_for_event",
    "module_dir",
    "module_paths",
    "platform_map",
]
