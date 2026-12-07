"""The platform map answers from a bounded number of database round trips.

On a fresh install the map for one project ran about 700 aggregates, each in its own savepoint,
which is over 2000 statements and 10-13 s. Aggregates now travel in batches without savepoints,
so the cost is bounded by the number of modules, not by the number of declared paths.
"""

from __future__ import annotations

import importlib
import uuid

import pytest
from sqlalchemy import event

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
def _clean_cache():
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
    await session.flush()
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
