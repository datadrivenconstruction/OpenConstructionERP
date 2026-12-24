"""Replacing a project from an archive never deletes what the archive cannot put back."""

from __future__ import annotations

import io
import json
import uuid
import zipfile
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import func, select

from app.modules.bim_hub.models import BIMElement, BIMModel
from app.modules.boq.models import BOQ, BOQActivityLog, BOQSnapshot, Position
from app.modules.documents.models import Document, ProjectPhoto
from app.modules.projects.bundle_export import export_bundle
from app.modules.projects.bundle_import import BundleError, import_bundle
from app.modules.projects.file_manager_schemas import ExportOptions
from app.modules.projects.service import ProjectService
from app.modules.risk.models import RiskItem
from app.modules.tendering.models import TenderBid, TenderPackage, TenderSealing
from tests.unit.test_bundle_carries_the_whole_project import (
    _add,
    _bundle,
    _rows,
    _seed,
    _snapshot,
    session,  # noqa: F401 - the fixture
)


async def _count(session, cls) -> int:  # noqa: F811
    return (await session.execute(select(func.count()).select_from(cls))).scalar_one()


async def _boq_id(session, project):  # noqa: F811
    return (await session.execute(select(BOQ.id).where(BOQ.project_id == project.id))).scalar_one()


async def _replace(session, raw, project):  # noqa: F811
    return await import_bundle(session, raw, mode="replace_existing", target_project_id=str(project.id))


def _rewrite(raw: bytes, change) -> bytes:
    """The archive with ``change(table, rows)`` applied to every table."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            body = src.read(name)
            if name.startswith("tables/"):
                rows = json.loads(body)
                change(name.removeprefix("tables/").removesuffix(".json"), rows)
                body = json.dumps(rows).encode()
            dst.writestr(name, body)
    return out.getvalue()


@pytest.mark.asyncio
async def test_refused_while_the_project_holds_tables_the_archive_left_out(session):  # noqa: F811
    source = await _seed(session)
    model = BIMModel(id=uuid.uuid4(), project_id=source.id, name="Arch")
    photo = ProjectPhoto(id=uuid.uuid4(), project_id=source.id, filename="a.jpg", file_path="a.jpg")
    document = Document(id=uuid.uuid4(), project_id=source.id, name="Plan.pdf")
    await _add(session, document, photo, model, BIMElement(id=uuid.uuid4(), model_id=model.id, stable_id="e1"))

    with pytest.raises(BundleError) as refused:
        await _replace(session, await _bundle(session, source), source)

    for kind in ("1 documents", "1 photos", "1 bim_models", "1 bim_elements"):
        assert kind in str(refused.value)
    for cls in (Document, ProjectPhoto, BIMModel, BIMElement):
        assert await _count(session, cls) == 1


@pytest.mark.asyncio
async def test_refused_when_a_model_would_come_back_without_its_elements(session):  # noqa: F811
    source = await _seed(session)
    model = BIMModel(id=uuid.uuid4(), project_id=source.id, name="Arch")
    await _add(session, model, BIMElement(id=uuid.uuid4(), model_id=model.id, stable_id="e1"))

    with pytest.raises(BundleError, match="1 bim_elements"):
        await _replace(session, await _bundle(session, source, "bim"), source)

    assert await _count(session, BIMElement) == 1


@pytest.mark.asyncio
async def test_refused_for_a_row_added_after_the_export(session):  # noqa: F811
    source = await _seed(session)
    raw = await _bundle(session, source)
    await _add(session, RiskItem(id=uuid.uuid4(), project_id=source.id, code="R1", title="Flood"))

    with pytest.raises(BundleError, match="1 risks"):
        await _replace(session, raw, source)

    assert await _count(session, RiskItem) == 1


@pytest.mark.asyncio
async def test_refused_when_rows_no_archive_carries_would_go_too(session):  # noqa: F811
    source = await _seed(session)
    boq_id = await _boq_id(session, source)
    await _add(session, BOQSnapshot(id=uuid.uuid4(), boq_id=boq_id, name="v1", snapshot_data={}))

    with pytest.raises(BundleError, match="1 boq_snapshot"):
        await _replace(session, await _bundle(session, source, "full"), source)

    assert await _count(session, BOQSnapshot) == 1


@pytest.mark.asyncio
async def test_refused_while_a_sealed_tender_is_not_opened(session):  # noqa: F811
    source = await _seed(session)
    package = TenderPackage(id=uuid.uuid4(), project_id=source.id, name="Facade")
    bid = TenderBid(id=uuid.uuid4(), package_id=package.id, company_name="B", total_amount="10")
    sealing = TenderSealing(id=uuid.uuid4(), package_id=package.id)
    await _add(session, package, bid, sealing)

    with pytest.raises(BundleError, match="sealed") as refused:
        await _replace(session, await _bundle(session, source), source)

    # How many bids came in stays hidden until the package is opened.
    assert "1 tender_packages" in str(refused.value)
    assert "tender_bids" not in str(refused.value)
    assert await _count(session, TenderBid) == await _count(session, TenderSealing) == 1


@pytest.mark.asyncio
async def test_refused_when_the_archive_lost_its_metadata(session):  # noqa: F811
    source = await _seed(session)
    risk = RiskItem(id=uuid.uuid4(), project_id=source.id, code="R1", title="Flood", metadata_={"k": "v"})
    await _add(session, risk)

    def damage(table, rows):
        for row in rows if table == "risks" else ():
            row["metadata"] = "MetaData()"

    raw = _rewrite(await _bundle(session, source), damage)
    with pytest.raises(BundleError, match="metadata of risks"):
        await _replace(session, raw, source)

    stored = select(RiskItem.metadata_).where(RiskItem.project_id == source.id)
    assert (await session.execute(stored)).scalar_one() == {"k": "v"}


@pytest.mark.asyncio
async def test_undone_when_a_row_of_the_project_cannot_be_put_back(session):  # noqa: F811
    source = await _seed(session)
    raw = await _bundle(session, source)
    await session.commit()
    expected = await _snapshot(session, source.id)

    def misplace(table, rows):
        for row in rows if table == "markups" else ():
            row["boq_id"] = str(uuid.uuid4())

    with pytest.raises(BundleError, match="1 markups"):
        await _replace(session, _rewrite(raw, misplace), source)

    assert await _snapshot(session, source.id) == expected


@pytest.mark.asyncio
async def test_a_replace_that_loses_nothing_undoes_later_edits(session):  # noqa: F811
    source = await _seed(session)
    expected = await _snapshot(session, source.id)
    raw = await _bundle(session, source)
    stmt = select(Position).where(Position.boq_id == await _boq_id(session, source), Position.ordinal == "01.01.001")
    (await _rows(session, stmt))[0].quantity = "99"
    await session.flush()

    result = await _replace(session, raw, source)

    assert result.warnings == []
    assert await _snapshot(session, source.id) == expected


@pytest.mark.asyncio
async def test_a_replace_keeps_links_from_rows_outside_the_archive(session):  # noqa: F811
    source = await _seed(session)
    boq_id = await _boq_id(session, source)
    before = datetime(2026, 1, 2, tzinfo=UTC)
    entry = BOQActivityLog(
        id=uuid.uuid4(),
        project_id=source.id,
        boq_id=boq_id,
        user_id=source.owner_id,
        action="boq.created",
        target_type="boq",
        description="created",
        updated_at=before,
    )
    await _add(session, entry)
    entry_id = entry.id

    await _replace(session, await _bundle(session, source), source)

    session.expire_all()
    stmt = select(BOQActivityLog.boq_id, BOQActivityLog.updated_at).where(BOQActivityLog.id == entry_id)
    assert tuple((await session.execute(stmt)).one()) == (boq_id, before)


@pytest.mark.asyncio
async def test_a_replace_without_the_files_keeps_the_stored_paths(session, tmp_path):  # noqa: F811
    source = await _seed(session)
    stored = tmp_path / "original-name.pdf"
    stored.write_bytes(b"plan")
    document = Document(id=uuid.uuid4(), project_id=source.id, name="Plan.pdf", file_path=str(stored))
    await _add(session, document)
    # The photo switch alone brings the document rows without their files.
    options = ExportOptions(include_photos=True)
    raw = await export_bundle(session, str(source.id), source.name, "KWD", None, options)

    await _replace(session, raw, source)

    session.expire_all()
    paths = select(Document.file_path).where(Document.project_id == source.id)
    assert (await session.execute(paths)).scalar_one() == str(stored)


@pytest.mark.asyncio
async def test_the_route_answers_409_and_names_what_would_be_lost(session):  # noqa: F811
    from app.modules.projects.router import post_import_bundle

    source = await _seed(session)
    raw = await _bundle(session, source)
    await _add(session, RiskItem(id=uuid.uuid4(), project_id=source.id, code="R1", title="Flood"))

    with pytest.raises(HTTPException) as refused:
        await post_import_bundle(
            user_id=str(source.owner_id),
            payload={"sub": str(source.owner_id), "role": "admin"},
            session=session,
            file=UploadFile(io.BytesIO(raw), filename="p.ocep"),
            mode="replace_existing",
            target_project_id=str(source.id),
            new_project_name=None,
            service=ProjectService(session, SimpleNamespace()),
        )

    assert refused.value.status_code == 409
    assert refused.value.detail["code"] == "bundle.replace_loses_rows"
    assert refused.value.detail["params"] == {"kinds": "1 risks"}
    assert "1 risks" in refused.value.detail["message"]
