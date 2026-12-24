"""A project bundle carries positions, markups, activities and the links between them."""

from __future__ import annotations

import io
import uuid
import zipfile

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select

from app.modules.bim_hub.models import BIMElement, BIMModel
from app.modules.boq.models import BOQ, BOQMarkup, Position
from app.modules.costmodel.models import BudgetLine
from app.modules.documents.models import Document, DocumentBIMLink
from app.modules.projects.bundle_export import (
    _import_class,
    _rows_for_table,
    export_bundle,
)
from app.modules.projects.bundle_import import BundleError, _all_table_defs, import_bundle, validate_bundle
from app.modules.projects.file_manager_schemas import ExportOptions
from app.modules.projects.models import Project, ProjectWBS
from app.modules.schedule.models import Activity, Schedule, ScheduleRelationship
from app.modules.users.models import User
from tests._pg import transactional_session

NEW_TABLES = ("positions", "markups", "activities", "schedule_relationships")


@pytest_asyncio.fixture
async def session():
    # Foreign keys stay on: the insert order on import is part of what is tested.
    async with transactional_session() as s:
        yield s


async def _add(session, *rows):
    for row in rows:
        session.add(row)
        await session.flush()


async def _seed(session, *, files: bool = False) -> Project:
    user = User(id=uuid.uuid4(), email=f"{uuid.uuid4().hex}@example.com", hashed_password="x", full_name="U")
    await _add(session, user)
    project = Project(id=uuid.uuid4(), name="Tower", owner_id=user.id, currency="KWD")
    await _add(session, project)
    boq = BOQ(id=uuid.uuid4(), project_id=project.id, name="Main")
    schedule = Schedule(id=uuid.uuid4(), project_id=project.id, name="Plan")
    await _add(session, boq, schedule)

    # Each child is inserted before its parent and linked afterwards, so the
    # export lists it first.
    wbs_child = ProjectWBS(id=uuid.uuid4(), project_id=project.id, code="1.1", name="Child")
    wbs_root = ProjectWBS(id=uuid.uuid4(), project_id=project.id, code="1", name="Root")
    await _add(session, wbs_child, wbs_root)
    wbs_child.parent_id = wbs_root.id

    def position(ordinal, quantity, rate, total, **extra):
        return Position(
            id=uuid.uuid4(),
            boq_id=boq.id,
            ordinal=ordinal,
            description=ordinal,
            unit="m3",
            quantity=quantity,
            unit_rate=rate,
            total=total,
            **extra,
        )

    leaf = position("01.01.001", "12.345", "3.250", "40.121", wbs_id=str(wbs_child.id))
    group = position("01.01", "0", "0", "0")
    section = position("01", "0", "0", "0")
    await _add(session, leaf, group, section)
    leaf.parent_id = group.id
    group.parent_id = section.id
    await _add(
        session,
        BOQMarkup(id=uuid.uuid4(), boq_id=boq.id, name="Overhead", percentage="7.5", scope_position_id=leaf.id),
    )

    def activity(name, **extra):
        return Activity(
            id=uuid.uuid4(), schedule_id=schedule.id, name=name, start_date="2027-01-01", end_date="2027-01-05", **extra
        )

    pour = activity("pour", boq_position_ids=[str(leaf.id)])
    works = activity("works")
    dig = activity("dig")
    await _add(session, pour, works, dig)
    pour.parent_id = works.id
    pour.dependencies = [{"activity_id": str(dig.id), "type": "FS", "lag_days": 2}]
    await _add(
        session,
        ScheduleRelationship(
            id=uuid.uuid4(), schedule_id=schedule.id, predecessor_id=dig.id, successor_id=pour.id, lag_days=2
        ),
        BudgetLine(
            id=uuid.uuid4(),
            project_id=project.id,
            category="material",
            boq_position_id=leaf.id,
            activity_id=pour.id,
            planned_amount="40.121",
        ),
    )
    if files:
        document = Document(id=uuid.uuid4(), project_id=project.id, name="Plan.pdf")
        model = BIMModel(id=uuid.uuid4(), project_id=project.id, name="Arch")
        element = BIMElement(id=uuid.uuid4(), model_id=model.id, stable_id="e1")
        await _add(session, document, model, element)
        await _add(session, DocumentBIMLink(id=uuid.uuid4(), document_id=document.id, bim_element_id=element.id))
    await session.flush()
    # Export reads rows afresh, as a request's own session would.
    session.expunge_all()
    return project


async def _rows(session, stmt):
    return (await session.execute(stmt)).scalars().all()


async def _snapshot(session, project_id):
    """The project's content with every link written as the name of its target."""
    session.expire_all()
    pid = uuid.UUID(str(project_id))
    positions = await _rows(session, select(Position).join(BOQ, BOQ.id == Position.boq_id).where(BOQ.project_id == pid))
    activities = await _rows(
        session, select(Activity).join(Schedule, Schedule.id == Activity.schedule_id).where(Schedule.project_id == pid)
    )
    wbs = await _rows(session, select(ProjectWBS).where(ProjectWBS.project_id == pid))
    markups = await _rows(session, select(BOQMarkup).join(BOQ, BOQ.id == BOQMarkup.boq_id).where(BOQ.project_id == pid))
    relationships = await _rows(
        session,
        select(ScheduleRelationship)
        .join(Schedule, Schedule.id == ScheduleRelationship.schedule_id)
        .where(Schedule.project_id == pid),
    )
    budget = await _rows(session, select(BudgetLine).where(BudgetLine.project_id == pid))

    pos = {str(p.id): p.ordinal for p in positions}
    act = {str(a.id): a.name for a in activities}
    node = {str(w.id): w.code for w in wbs}

    def name(table, value):
        return None if value is None else table.get(str(value), "outside")

    return {
        "currency": (await session.execute(select(Project.currency).where(Project.id == pid))).scalar_one(),
        "positions": sorted(
            (p.ordinal, name(pos, p.parent_id) or "", name(node, p.wbs_id) or "", p.quantity, p.unit_rate, p.total)
            for p in positions
        ),
        "wbs": sorted((w.code, name(node, w.parent_id) or "") for w in wbs),
        "markups": [(m.name, str(m.percentage), name(pos, m.scope_position_id)) for m in markups],
        "activities": sorted(
            (
                a.name,
                name(act, a.parent_id) or "",
                [name(pos, i) for i in a.boq_position_ids],
                [name(act, d["activity_id"]) for d in a.dependencies],
            )
            for a in activities
        ),
        "relationships": [(name(act, r.predecessor_id), name(act, r.successor_id), r.lag_days) for r in relationships],
        "budget": [(str(b.planned_amount), name(pos, b.boq_position_id), name(act, b.activity_id)) for b in budget],
    }


async def _bundle(session, project, scope="metadata_only") -> bytes:
    return await export_bundle(session, str(project.id), project.name, "KWD", None, ExportOptions(scope=scope))


@pytest.mark.parametrize("scope", ["metadata_only", "documents", "bim", "dwg", "full"])
@pytest.mark.asyncio
async def test_new_project_import_matches_the_source(session, scope):
    source = await _seed(session, files=True)
    expected = await _snapshot(session, source.id)
    assert expected["positions"][2] == ("01.01.001", "01.01", "1.1", "12.345", "3.250", "40.121")
    assert expected["relationships"] == [("dig", "pour", 2)]
    raw = await _bundle(session, source, scope)

    first = await import_bundle(session, raw, mode="new_project")
    second = await import_bundle(session, raw, mode="new_project")

    assert await _snapshot(session, first.project_id) == expected
    assert await _snapshot(session, second.project_id) == expected
    # Links to model elements need the models, which this scope leaves out.
    assert [w.split(":")[0] for w in first.warnings] == (
        ["Skipped 1 document_bim_links row(s)"] if scope == "documents" else []
    )


@pytest.mark.asyncio
async def test_merge_is_idempotent_and_restores_a_nested_row(session):
    source = await _seed(session)
    expected = await _snapshot(session, source.id)
    raw = await _bundle(session, source)

    again = await import_bundle(session, raw, mode="merge_into_existing", target_project_id=str(source.id))
    assert sum(again.imported_counts.values()) == 0
    assert await _snapshot(session, source.id) == expected

    stmt = select(Position).join(BOQ, BOQ.id == Position.boq_id).where(BOQ.project_id == source.id)
    leaf = next(p for p in await _rows(session, stmt) if p.ordinal == "01.01.001")
    await session.delete(leaf)
    await session.flush()

    restored = await import_bundle(session, raw, mode="merge_into_existing", target_project_id=str(source.id))

    assert restored.imported_counts["positions"] == 1
    after = await _snapshot(session, source.id)
    assert after["positions"] == expected["positions"]


@pytest.mark.asyncio
async def test_a_copy_does_not_point_back_at_rows_of_the_source(session):
    source = await _seed(session)
    boqs = select(BOQ.id).where(BOQ.project_id == source.id)
    shared, variation, left = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    positions = await _rows(session, select(Position).where(Position.boq_id.in_(boqs)).order_by(Position.ordinal))
    for row in positions[:2]:
        row.link_group_id = shared
    positions[0].cost_line_id = left
    positions[0].contract_id = str(left)
    (await _rows(session, select(BOQ).where(BOQ.project_id == source.id)))[0].variation_request_id = variation
    stmt = select(Activity).join(Schedule, Schedule.id == Activity.schedule_id).where(Schedule.project_id == source.id)
    (await _rows(session, stmt))[0].calendar_id = left
    await session.flush()

    result = await import_bundle(session, await _bundle(session, source), mode="new_project")

    session.expire_all()
    pid = uuid.UUID(result.project_id)
    boq = (await _rows(session, select(BOQ).where(BOQ.project_id == pid)))[0]
    copied = await _rows(session, select(Position).where(Position.boq_id == boq.id).order_by(Position.ordinal))
    groups = [p.link_group_id for p in copied]
    assert groups[0] == groups[1] != shared and groups[0] is not None and groups[2] is None
    assert boq.variation_request_id not in (None, variation)
    assert (copied[0].cost_line_id, copied[0].contract_id) == (None, None)
    stmt = select(Activity.calendar_id).join(Schedule, Schedule.id == Activity.schedule_id)
    assert set(await _rows(session, stmt.where(Schedule.project_id == pid))) == {None}


@pytest.mark.asyncio
async def test_merge_keeps_a_link_the_target_project_owns(session):
    source = await _seed(session)
    model = BIMModel(id=uuid.uuid4(), project_id=source.id, name="Arch")
    await _add(session, model)
    boqs = select(BOQ.id).where(BOQ.project_id == source.id)
    stmt = select(Position).where(Position.boq_id.in_(boqs), Position.ordinal == "01.01.001")
    leaf = (await _rows(session, stmt))[0]
    model_id = str(model.id)
    leaf.cad_model_id = model_id
    await session.flush()
    raw = await _bundle(session, source)
    await session.delete(leaf)
    await session.flush()

    await import_bundle(session, raw, mode="merge_into_existing", target_project_id=str(source.id))

    session.expire_all()
    assert (await _rows(session, stmt))[0].cad_model_id == model_id


@pytest.mark.asyncio
async def test_more_element_ids_than_one_statement_can_bind(session):
    source = await _seed(session)
    elements = [str(uuid.uuid4()) for _ in range(33_000)]
    stmt = select(Position).join(BOQ, BOQ.id == Position.boq_id).where(Position.ordinal == "01.01.001")
    (await _rows(session, stmt.where(BOQ.project_id == source.id)))[0].cad_element_ids = elements
    await session.flush()

    result = await import_bundle(session, await _bundle(session, source), mode="new_project")

    session.expire_all()
    copy = (await _rows(session, stmt.where(BOQ.project_id == uuid.UUID(result.project_id))))[0]
    # Ids that name no database row are CAD ids and are kept.
    assert copy.cad_element_ids == elements


@pytest.mark.asyncio
async def test_replace_twice_keeps_one_copy(session):
    source = await _seed(session)
    expected = await _snapshot(session, source.id)
    raw = await _bundle(session, source)

    for _ in range(2):
        await import_bundle(session, raw, mode="replace_existing", target_project_id=str(source.id))

    assert await _snapshot(session, source.id) == expected


def _without_child_tables(raw: bytes) -> bytes:
    """The archive as an earlier version wrote it."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            if name not in {f"tables/{t}.json" for t in NEW_TABLES}:
                dst.writestr(name, src.read(name))
    return out.getvalue()


@pytest.mark.asyncio
async def test_replace_from_an_old_archive_is_refused_while_rows_would_be_lost(session):
    source = await _seed(session)
    expected = await _snapshot(session, source.id)
    old = _without_child_tables(await _bundle(session, source))

    with pytest.raises(BundleError, match="3 positions, 1 markups, 3 activities.*new project"):
        await import_bundle(session, old, mode="replace_existing", target_project_id=str(source.id))

    assert await _snapshot(session, source.id) == expected
    assert any("not in this archive" in w for w in validate_bundle(old).warnings)


@pytest.mark.asyncio
async def test_replace_from_an_old_archive_is_allowed_when_nothing_would_be_lost(session):
    source = await _seed(session)
    old = _without_child_tables(await _bundle(session, source))
    for model in (BOQ, Schedule):
        await session.execute(delete(model).where(model.project_id == source.id))

    result = await import_bundle(session, old, mode="replace_existing", target_project_id=str(source.id))

    assert result.imported_counts["boqs"] == 1
    assert len([w for w in result.warnings if "not in this archive" in w]) == 2


@pytest.mark.asyncio
async def test_an_archive_without_the_child_tables_imports_and_says_so(session):
    source = await _seed(session)
    old = _without_child_tables(await _bundle(session, source))

    result = await import_bundle(session, old, mode="new_project")

    imported = await _snapshot(session, result.project_id)
    assert imported["positions"] == imported["activities"] == []
    assert imported["budget"] == [("40.121", None, None)]
    missing = [w for w in result.warnings if "not in this archive" in w]
    assert [w.split(" were")[0] for w in missing] == ["positions and markups", "activities"]


@pytest.mark.asyncio
async def test_an_empty_bill_is_not_reported_as_an_old_archive(session):
    source = await _seed(session)
    boq_ids = select(BOQ.id).where(BOQ.project_id == source.id)
    for markup in await _rows(session, select(BOQMarkup).where(BOQMarkup.boq_id.in_(boq_ids))):
        await session.delete(markup)
    await session.flush()
    stmt = select(Position).where(Position.boq_id.in_(boq_ids))
    for row in sorted(await _rows(session, stmt), key=lambda p: -len(p.ordinal)):
        await session.delete(row)
        await session.flush()
    assert (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one() == 0

    result = await import_bundle(session, await _bundle(session, source), mode="new_project")

    assert not [w for w in result.warnings if "not in this archive" in w]


@pytest.mark.asyncio
async def test_every_declared_table_has_a_way_to_reach_its_project(session):
    from app.modules.projects.bundle_export import _PARENT_SCOPED

    declared = _all_table_defs()
    order = [key for key, *_ in declared]
    for key, module_path, class_name, _optional in declared:
        cls = _import_class(module_path, class_name)
        assert cls is not None, key
        if key in _PARENT_SCOPED:
            parent, fk = _PARENT_SCOPED[key]
            assert fk in cls.__table__.columns, key
            assert order.index(parent) < order.index(key), key
        await _rows_for_table(session, str(uuid.uuid4()), key, module_path, class_name)

    with pytest.raises(RuntimeError, match="no project_id"):
        await _rows_for_table(session, str(uuid.uuid4()), "unruled", "app.modules.boq.models", "Position")
