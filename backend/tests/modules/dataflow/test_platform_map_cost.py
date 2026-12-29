"""The platform map answers from a bounded number of database round trips.

On a fresh install the map for one project ran about 700 aggregates, each in its own savepoint,
which is over 2000 statements and 10-13 s. Aggregates now travel in batches without savepoints,
so the cost is bounded by the number of modules, not by the number of declared paths.
"""

from __future__ import annotations

import importlib
import uuid

import pytest
from sqlalchemy import event, func, null, select

from app.core.module_loader import ModuleLoader
from app.modules.dataflow import live, service
from app.modules.dataflow.graph import build_graph, module_dir
from app.modules.projects.models import Project
from app.modules.punchlist.models import PunchItem


@pytest.fixture(scope="module")
def graph():
    loader = ModuleLoader()
    found = {m.name: m for m in loader.discover()}
    for name in found:
        try:
            importlib.import_module(f"app.modules.{module_dir(name)}.models")
        except ImportError:
            continue
    return build_graph(found, frozenset(found))


@pytest.fixture(autouse=True)
def _clean_cache(monkeypatch):
    # These tests judge the numbers and the round trips. The live time limit would judge the machine.
    real = live._set_timeout

    async def _generous(session, *_args) -> None:
        await real(session, 60_000)

    monkeypatch.setattr(live, "_set_timeout", _generous)
    service.clear_cache()
    yield
    service.clear_cache()


async def _seed(session) -> uuid.UUID:
    project = Project(name="P", owner_id=uuid.uuid4())
    session.add(project)
    await session.flush()
    for i in range(3):
        session.add(
            PunchItem(project_id=project.id, title=f"t{i}", description="", photos=[], metadata_={}, reopen_history=[])
        )
    # Committed, as in the app: a measure that fails rolls the session back.
    await session.commit()
    return project.id


def _count_statements(session):
    seen: list[str] = []

    def on_execute(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        seen.append(statement)

    target = session.bind.sync_connection
    event.listen(target, "before_cursor_execute", on_execute)
    return seen, lambda: event.remove(target, "before_cursor_execute", on_execute)


async def test_map_statement_count_is_bounded_by_modules(session, graph):
    project_id = await _seed(session)
    declared = [n for n in graph.manifests if graph.declaration(n) is not None]
    units = sum(len(graph.declaration(n).entities) + len(graph.declaration(n).paths()) for n in declared)
    seen, stop = _count_statements(session)
    try:
        result = await service.platform_map(session, graph, project_id, lambda _m: True, lambda _m: True)
    finally:
        stop()
    assert any(m.counts for m in result.modules)
    # A timeout and a union per batch of BATCH_SIZE measures, plus room for stale rules; the old cost was
    # three statements per measure.
    assert units > 2 * len(declared), "the declarations shrank; the bound below no longer says anything"
    assert len(seen) <= 2 * (units // live.BATCH_SIZE + 1) + 20, (
        f"{len(seen)} statements for {len(declared)} modules, {units} measures"
    )


async def test_batched_numbers_equal_one_by_one(session, graph):
    project_id = await _seed(session)
    modules = [n for n in sorted(graph.manifests) if graph.declaration(n) is not None]
    plans = []
    for name in modules:
        decl = graph.declaration(name)
        plans += [live.plan_entity(graph, name, e, project_id) for e in decl.entities]
        plans += [live.plan_path(graph, name, p, project_id) for _d, p in decl.paths() if p.module in graph.loaded]
    batched = await live.measure_batch(session, plans)
    await live.prepare(session)
    single = [p.answer if p.stmt is None else await live.run_measure(session, p.stmt) for p in plans]
    assert batched == single
    assert any(r.get("count") for r in batched)
    # Two unread numbers are equal too, and prove nothing.
    unread = [str(p.stmt) for p, r in zip(plans, batched, strict=True) if p.stmt is not None and r["state"] != "ok"]
    assert not unread, unread


async def test_one_unread_number_is_said_and_leaves_the_others_exact(session, graph, monkeypatch):
    project_id = await _seed(session)

    async def _map():
        service.clear_cache()
        return await service.platform_map(session, graph, project_id, lambda _m: True, lambda _m: True)

    before = await _map()
    real = live.plan_entity
    model = graph.declaration("oe_punchlist").entities[0].model

    def _failing(g, module, entity, pid):
        if (module, entity.model) == ("oe_punchlist", model):
            return live.Plan(select(func.count(), func.count() / 0, null()).select_from(PunchItem))
        return real(g, module, entity, pid)

    monkeypatch.setattr(live, "plan_entity", _failing)
    after = await _map()

    was = {m.name: m for m in before.modules}
    now = {m.name: m for m in after.modules}
    assert (was["oe_punchlist"].count or 0) >= 3
    assert (now["oe_punchlist"].count, now["oe_punchlist"].state) == (None, "unknown")
    assert model not in now["oe_punchlist"].counts
    assert {n: (m.count, m.state) for n, m in now.items() if n != "oe_punchlist"} == {
        n: (m.count, m.state) for n, m in was.items() if n != "oe_punchlist"
    }


async def test_records_that_belong_to_no_project_do_not_make_a_total_unreadable(session, graph):
    project_id = await _seed(session)
    entity = next(e for e in graph.declaration("oe_users").entities if e.model == "User")
    raw = await live.measure_entity(session, graph, "oe_users", entity, project_id)
    assert raw == {"state": "unknown", "reason": live.NOT_PER_PROJECT}
    data = await service.platform_map(session, graph, project_id, lambda _m: True, lambda _m: True)
    assert [m.name for m in data.modules if m.state != "ok"] == []
    assert all(m.count is not None for m in data.modules if m.declared and m.installed)


async def test_a_link_with_one_unread_path_has_no_partial_count(session, graph, monkeypatch):
    project_id = await _seed(session)
    pairs: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for name in sorted(graph.manifests):
        decl = graph.declaration(name)
        for direction, path in decl.paths() if decl is not None and name in graph.loaded else ():
            pair = (path.module, name) if direction == "in" else (name, path.module)
            pairs.setdefault(pair, []).append((name, path.via))
    edges = {(e.source, e.target) for e in graph.edges if e.kind == "declared"}
    pair, declared = next((p, d) for p, d in pairs.items() if len(d) > 1 and p in edges)
    # The first one read: a later path that answers must not cover it up.
    unread = declared[0]
    real = live.plan_path

    def _failing(g, module, path, pid):
        if (module, path.via) == unread:
            return live.Plan(select(func.count(), func.count() / 0, null()).select_from(PunchItem))
        return real(g, module, path, pid)

    monkeypatch.setattr(live, "plan_path", _failing)
    data = await service.platform_map(session, graph, project_id, lambda _m: True, lambda _m: True)
    edge = next(e for e in data.edges if (e.source, e.target) == pair and e.kind == "declared")
    assert (edge.count, edge.state) == (None, "unknown")
