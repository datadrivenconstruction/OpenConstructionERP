"""A project bundle imports where the rows it refers to are missing or already present."""

from __future__ import annotations

import io
import uuid
from types import SimpleNamespace

import pytest
from fastapi import UploadFile
from sqlalchemy import delete, select

from app.modules.assemblies.models import Assembly, Component
from app.modules.bim_hub.models import BIMElement, BIMModel
from app.modules.changeorders.models import ChangeOrder, ChangeOrderItem
from app.modules.documents.models import Document, DocumentBIMLink
from app.modules.projects.bundle_import import _all_table_defs, _import_class, import_bundle
from app.modules.projects.models import Project
from app.modules.projects.service import ProjectService
from app.modules.risk.models import RiskItem
from app.modules.schedule.models import Schedule, ScheduleRelationship
from app.modules.users.models import User
from tests.unit.test_bundle_carries_the_whole_project import (
    _add,
    _bundle,
    _rows,
    _seed,
    _snapshot,
    session,  # noqa: F401 - the fixture
)


def _user() -> User:
    return User(id=uuid.uuid4(), email=f"{uuid.uuid4().hex}@example.com", hashed_password="x", full_name="U")


async def _forget(session, source, *users) -> None:  # noqa: F811
    """Leave the database as an instance that never held the source project or its people."""
    await session.execute(delete(Project).where(Project.id == source.id))
    await session.execute(delete(User).where(User.id.in_([source.owner_id, *(u.id for u in users)])))
    session.expunge_all()


@pytest.mark.asyncio
async def test_a_project_from_another_server_belongs_to_the_importing_user(session):  # noqa: F811
    from app.modules.projects.router import post_import_bundle

    source = await _seed(session)
    await _add(session, Assembly(id=uuid.uuid4(), code="A1", name="Wall", unit="m2", project_id=source.id))
    expected = await _snapshot(session, source.id)
    raw = await _bundle(session, source)
    await session.execute(delete(Assembly).where(Assembly.project_id == source.id))
    await _forget(session, source)
    importer = _user()
    await _add(session, importer)

    result = await post_import_bundle(
        user_id=str(importer.id),
        payload={"sub": str(importer.id), "role": "admin"},
        session=session,
        file=UploadFile(io.BytesIO(raw), filename="p.ocep"),
        mode="new_project",
        target_project_id=None,
        new_project_name=None,
        service=ProjectService(session, SimpleNamespace()),
    )

    pid = uuid.UUID(result.project_id)
    assert (await session.execute(select(Project.owner_id).where(Project.id == pid))).scalar_one() == importer.id
    assert (await session.execute(select(Assembly.owner_id).where(Assembly.project_id == pid))).scalar_one() == (
        importer.id
    )
    assert await _snapshot(session, pid) == expected


@pytest.mark.asyncio
async def test_optional_links_to_rows_this_server_does_not_have_are_cleared(session):  # noqa: F811
    source = await _seed(session)
    responsible = _user()
    await _add(session, responsible)
    await _add(
        session,
        RiskItem(id=uuid.uuid4(), project_id=source.id, code="R1", title="Flood", owner_user_id=responsible.id),
        RiskItem(id=uuid.uuid4(), project_id=source.id, code="R2", title="Frost", owner_user_id=source.owner_id),
    )
    raw = await _bundle(session, source)
    await session.execute(delete(Project).where(Project.id == source.id))
    await session.execute(delete(User).where(User.id == responsible.id))
    session.expunge_all()

    result = await import_bundle(session, raw, mode="new_project")

    stmt = select(RiskItem.code, RiskItem.owner_user_id).where(RiskItem.project_id == uuid.UUID(result.project_id))
    owners = {code: owner for code, owner in (await session.execute(stmt)).all()}
    assert owners == {"R1": None, "R2": source.owner_id}
    assert [w for w in result.warnings if "risks.owner_user_id on 1 row" in w]


@pytest.mark.asyncio
async def test_a_link_to_an_element_that_is_nowhere_does_not_stop_the_import(session):  # noqa: F811
    source = await _seed(session, files=True)
    raw = await _bundle(session, source, "documents")
    await session.execute(delete(BIMModel).where(BIMModel.project_id == source.id))
    session.expunge_all()

    result = await import_bundle(session, raw, mode="new_project")

    assert (result.imported_counts["documents"], result.imported_counts["document_bim_links"]) == (1, 0)
    assert [w for w in result.warnings if "1 document_bim_links row(s)" in w]


def test_every_table_is_imported_after_the_tables_it_refers_to():
    order = {_import_class(module, name).__tablename__: n for n, (_k, module, name, _o) in enumerate(_all_table_defs())}
    for _key, module, name, _optional in _all_table_defs():
        table = _import_class(module, name).__table__
        for column in table.columns:
            for fk in column.foreign_keys:
                assert order.get(fk.column.table.name, -1) <= order[table.name], f"{table.name}.{column.name}"


async def _document_links(session, project_id):  # noqa: F811
    stmt = (
        select(Document.name, BIMElement.stable_id, BIMModel.project_id)
        .join(DocumentBIMLink, DocumentBIMLink.document_id == Document.id)
        .join(BIMElement, BIMElement.id == DocumentBIMLink.bim_element_id)
        .join(BIMModel, BIMModel.id == BIMElement.model_id)
        .where(Document.project_id == uuid.UUID(str(project_id)))
    )
    return [tuple(row) for row in (await session.execute(stmt)).all()]


@pytest.mark.parametrize("mode", ["new_project", "replace_existing"])
@pytest.mark.asyncio
async def test_a_document_linked_to_a_model_element_comes_along(session, mode):  # noqa: F811
    source = await _seed(session, files=True)
    raw = await _bundle(session, source, "full")

    result = await import_bundle(session, raw, mode=mode, target_project_id=str(source.id))

    pid = uuid.UUID(result.project_id)
    assert await _document_links(session, pid) == [("Plan.pdf", "e1", pid)]


@pytest.mark.asyncio
async def test_a_copy_of_an_assembly_gets_a_free_code(session):  # noqa: F811
    source = await _seed(session)
    assembly = Assembly(id=uuid.uuid4(), code="A1", name="Wall", unit="m2", project_id=source.id)
    part = Component(id=uuid.uuid4(), assembly_id=assembly.id, description="Brick", unit="pcs")
    await _add(session, assembly, part)
    raw = await _bundle(session, source)

    results = [await import_bundle(session, raw, mode="new_project") for _ in range(2)]

    codes = [
        (
            await session.execute(select(Assembly.code).where(Assembly.project_id == uuid.UUID(r.project_id)))
        ).scalar_one()
        for r in results
    ]
    assert codes == ["A1-2", "A1-3"]
    assert [r.imported_counts["assembly_components"] for r in results] == [1, 1]
    assert [w for w in results[0].warnings if "A1-2" in w]


@pytest.mark.asyncio
async def test_a_replace_keeps_the_code_of_the_projects_own_assembly(session):  # noqa: F811
    source = await _seed(session)
    await _add(session, Assembly(id=uuid.uuid4(), code="A1", name="Wall", unit="m2", project_id=source.id))
    raw = await _bundle(session, source)

    result = await import_bundle(session, raw, mode="replace_existing", target_project_id=str(source.id))

    codes = select(Assembly.code).where(Assembly.project_id == source.id)
    assert (await session.execute(codes)).scalar_one() == "A1"
    assert result.warnings == []


@pytest.mark.asyncio
async def test_merge_skips_a_link_that_was_made_again(session):  # noqa: F811
    source = await _seed(session)
    expected = await _snapshot(session, source.id)
    raw = await _bundle(session, source)
    stmt = select(ScheduleRelationship).join(Schedule, Schedule.id == ScheduleRelationship.schedule_id)
    old = (await _rows(session, stmt.where(Schedule.project_id == source.id)))[0]
    again = ScheduleRelationship(
        id=uuid.uuid4(),
        schedule_id=old.schedule_id,
        predecessor_id=old.predecessor_id,
        successor_id=old.successor_id,
        lag_days=2,
    )
    await session.delete(old)
    await session.flush()
    await _add(session, again)

    result = await import_bundle(session, raw, mode="merge_into_existing", target_project_id=str(source.id))

    assert await _snapshot(session, source.id) == expected
    assert result.skipped_counts["schedule_relationships"] == 1
    assert [w for w in result.warnings if "schedule_relationships" in w and "already exists" in w]


@pytest.mark.asyncio
async def test_merge_leaves_out_the_items_of_a_change_order_it_skips(session):  # noqa: F811
    source = await _seed(session)
    order = ChangeOrder(id=uuid.uuid4(), project_id=source.id, code="CO-1", title="Extra")
    await _add(session, order, ChangeOrderItem(id=uuid.uuid4(), change_order_id=order.id, description="Door"))
    raw = await _bundle(session, source)
    await session.execute(delete(ChangeOrder).where(ChangeOrder.id == order.id))
    session.expunge_all()
    await _add(session, ChangeOrder(id=uuid.uuid4(), project_id=source.id, code="CO-1", title="Extra, again"))

    result = await import_bundle(session, raw, mode="merge_into_existing", target_project_id=str(source.id))

    titles = select(ChangeOrder.title).where(ChangeOrder.project_id == source.id)
    assert list((await session.execute(titles)).scalars()) == ["Extra, again"]
    assert (result.skipped_counts["change_orders"], result.skipped_counts["change_order_items"]) == (1, 1)
