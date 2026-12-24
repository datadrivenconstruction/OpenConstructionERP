"""Imported rows attach only to rows of the project they are imported into."""

from __future__ import annotations

import io
import json
import uuid
import zipfile

import pytest
from sqlalchemy import delete, func, select

from app.modules.boq.models import BOQ, Position
from app.modules.documents.models import Document, DocumentBIMLink
from app.modules.projects.bundle_import import import_bundle
from app.modules.projects.models import Project
from app.modules.property_dev.models import Buyer, Development, Plot, SalesContract
from app.modules.schedule.models import Activity
from app.modules.tendering.models import TenderPackage
from tests.unit.test_bundle_carries_the_whole_project import (
    _add,
    _bundle,
    _seed,
    session,  # noqa: F401 - the fixture
)

MODES = ["new_project", "merge_into_existing", "replace_existing"]


def _only_tables(raw: bytes, *tables: str) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            if not name.startswith("tables/") or name in {f"tables/{t}.json" for t in tables}:
                dst.writestr(name, src.read(name))
    return out.getvalue()


def _with_new_ids(raw: bytes, table: str) -> bytes:
    """The archive with fresh row ids in ``table``, so none of them is present yet."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            body = src.read(name)
            if name == f"tables/{table}.json":
                rows = json.loads(body)
                for row in rows:
                    row["id"], row["parent_id"] = str(uuid.uuid4()), None
                body = json.dumps(rows).encode()
            dst.writestr(name, body)
    return out.getvalue()


async def _empty_project(session, owner_id) -> Project:  # noqa: F811
    project = Project(id=uuid.uuid4(), name="Other", owner_id=owner_id, currency="EUR")
    await _add(session, project)
    return project


async def _count(session, cls, *where) -> int:  # noqa: F811
    return (await session.execute(select(func.count()).select_from(cls).where(*where))).scalar_one()


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("child", ["positions", "activities"])
@pytest.mark.asyncio
async def test_rows_without_their_parent_table_stay_out_of_other_projects(session, mode, child):  # noqa: F811
    source = await _seed(session)
    raw = _with_new_ids(_only_tables(await _bundle(session, source), "projects", child), child)
    target = await _empty_project(session, source.owner_id)
    cls = {"positions": Position, "activities": Activity}[child]
    before = await _count(session, cls)

    result = await import_bundle(session, raw, mode=mode, target_project_id=str(target.id))

    assert await _count(session, cls) == before
    assert result.imported_counts[child] == 0
    assert [w for w in result.warnings if f"3 {child} row(s)" in w]


@pytest.mark.asyncio
async def test_a_copy_of_documents_does_not_link_to_the_models_of_the_source(session):  # noqa: F811
    source = await _seed(session, files=True)

    result = await import_bundle(session, await _bundle(session, source, "documents"), mode="new_project")

    copied = select(Document.id).where(Document.project_id == uuid.UUID(result.project_id))
    assert await _count(session, DocumentBIMLink, DocumentBIMLink.document_id.in_(copied)) == 0
    assert [w for w in result.warnings if "1 document_bim_links row(s)" in w]


@pytest.mark.asyncio
async def test_merge_keeps_a_document_link_to_the_projects_own_element(session):  # noqa: F811
    source = await _seed(session, files=True)
    raw = await _bundle(session, source, "documents")
    await session.execute(delete(Document).where(Document.project_id == source.id))
    session.expunge_all()

    await import_bundle(session, raw, mode="merge_into_existing", target_project_id=str(source.id))

    assert await _count(session, DocumentBIMLink) == 1


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.asyncio
async def test_a_tender_package_names_only_a_bill_of_its_own_project(session, mode):  # noqa: F811
    source = await _seed(session)
    other = await _seed(session)
    foreign = (await session.execute(select(BOQ.id).where(BOQ.project_id == other.id))).scalar_one()
    package = TenderPackage(id=uuid.uuid4(), project_id=source.id, name="Facade", boq_id=foreign)
    await _add(session, package)
    raw = await _bundle(session, source)
    if mode == "merge_into_existing":
        await session.execute(delete(TenderPackage).where(TenderPackage.id == package.id))
    session.expunge_all()

    result = await import_bundle(session, raw, mode=mode, target_project_id=str(source.id))

    stmt = select(TenderPackage.boq_id).where(TenderPackage.project_id == uuid.UUID(result.project_id))
    assert (await session.execute(stmt)).scalar_one() is None


@pytest.mark.asyncio
async def test_a_tender_package_keeps_the_bill_of_its_own_project(session):  # noqa: F811
    source = await _seed(session)
    own = (await session.execute(select(BOQ.id).where(BOQ.project_id == source.id))).scalar_one()
    await _add(session, TenderPackage(id=uuid.uuid4(), project_id=source.id, name="Facade", boq_id=own))

    result = await import_bundle(session, await _bundle(session, source), mode="new_project")

    pid = uuid.UUID(result.project_id)
    copied = (await session.execute(select(BOQ.id).where(BOQ.project_id == pid))).scalar_one()
    stmt = select(TenderPackage.boq_id).where(TenderPackage.project_id == pid)
    assert (await session.execute(stmt)).scalar_one() == copied


async def _seed_sale(session, project):  # noqa: F811
    development = Development(id=uuid.uuid4(), project_id=project.id, code="D1", name="Park")
    plot = Plot(id=uuid.uuid4(), development_id=development.id, plot_number="1")
    await _add(session, development, plot)
    buyer = Buyer(id=uuid.uuid4(), development_id=development.id, full_name="B", email="b@example.com")
    contract = SalesContract(id=uuid.uuid4(), plot_id=plot.id, contract_number="SPA-1")
    await _add(session, buyer, contract)
    return str(contract.id), str(buyer.id)


@pytest.mark.parametrize(("mode", "kept"), list(zip(MODES, [False, False, True], strict=True)))
@pytest.mark.asyncio
async def test_a_document_names_only_a_sale_of_its_own_project(session, mode, kept):  # noqa: F811
    # Nothing but the document, so that a replace from this scope loses no rows.
    source = await _empty_project(session, (await _seed(session)).owner_id)
    contract_id, buyer_id = await _seed_sale(session, source)
    document = Document(
        id=uuid.uuid4(),
        project_id=source.id,
        name="SPA.pdf",
        category="spa",
        metadata_={"sales_contract_id": contract_id, "buyer_id": buyer_id, "note": "kept"},
    )
    await _add(session, document)
    raw = await _bundle(session, source, "documents")
    target = source
    if mode == "merge_into_existing":
        await session.execute(delete(Document).where(Document.id == document.id))
        target = await _empty_project(session, source.owner_id)
    session.expunge_all()

    result = await import_bundle(session, raw, mode=mode, target_project_id=str(target.id))

    stmt = select(Document.metadata_).where(Document.project_id == uuid.UUID(result.project_id))
    stored = (await session.execute(stmt)).scalar_one()
    expected = (contract_id, buyer_id) if kept else (None, None)
    assert (stored.get("sales_contract_id"), stored.get("buyer_id"), stored["note"]) == (*expected, "kept")
