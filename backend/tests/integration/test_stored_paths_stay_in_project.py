# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A path kept in a row is read, served or deleted only inside the project the row belongs to.

Every test plants a file of project B and a row of project A that names it.
"""

from __future__ import annotations

import io
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException

from app.core import storage
from app.modules.boq import position_images
from app.modules.documents import service as documents
from app.modules.documents.models import Document, FolderPermission, ProjectPhoto, Sheet
from app.modules.documents.schemas import DocumentUpdate
from app.modules.file_trash.models import FileTrash
from app.modules.file_trash.router import soft_delete
from app.modules.file_trash.schemas import TrashSoftDeleteRequest
from app.modules.file_trash.service import FileTrashService, purge_expired_trash
from app.modules.projects.models import Project
from app.modules.teams.models import Team, TeamMembership
from app.modules.users.models import User
from tests._pg import transactional_session


def _png() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 10, 10)).save(out, format="PNG")
    return out.getvalue()


@pytest_asyncio.fixture
async def ctx(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    monkeypatch.setattr(storage, "resolve_data_dir", lambda: tmp_path)
    monkeypatch.setattr(storage, "safe_data_roots", lambda: [tmp_path.resolve()])
    monkeypatch.setattr(documents, "UPLOAD_BASE", uploads)
    async with transactional_session() as session:
        users = [
            User(email=f"{name}-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="editor")
            for name in ("owner", "member", "other")
        ]
        session.add_all(users)
        await session.flush()
        mine = Project(name="A", owner_id=users[0].id)
        theirs = Project(name="B", owner_id=users[2].id)
        session.add_all([mine, theirs])
        await session.flush()
        files = {}
        for project in (mine, theirs):
            folder = uploads / str(project.id)
            folder.mkdir(parents=True)
            files[project.id] = folder / "plan.png"
            files[project.id].write_bytes(_png())
        yield SimpleNamespace(
            session=session,
            owner=users[0],
            member=users[1],
            mine=mine,
            theirs=theirs,
            own=files[mine.id],
            secret=files[theirs.id],
            root=tmp_path,
        )


async def _document(ctx, **kw) -> Document:
    doc = Document(
        **{
            "project_id": ctx.mine.id,
            "name": "plan.png",
            "category": "photo",
            "mime_type": "image/png",
            "file_size": 100,
            "file_path": str(ctx.own),
            **kw,
        }
    )
    ctx.session.add(doc)
    await ctx.session.flush()
    return doc


async def test_the_gate_admits_own_files_and_refuses_the_rest(ctx) -> None:
    gate = storage.project_stored_file
    assert gate(str(ctx.own), ctx.mine.id) == ctx.own.resolve()
    assert gate(f"{ctx.mine.id}/plan.png", ctx.mine.id, primary_root=ctx.root / "uploads") == ctx.own.resolve()
    config = ctx.root / "secret.env"
    config.write_text("x")
    shared = ctx.root / "uploads" / "_shared" / "demo.pdf"
    shared.parent.mkdir(parents=True, exist_ok=True)
    shared.write_bytes(b"x")
    assert gate(str(shared), ctx.mine.id, primary_root=ctx.root / "uploads") == shared.resolve()
    for bad in (str(ctx.secret), str(config), f"{ctx.mine.id}/../{ctx.theirs.id}/plan.png", "", None, "a\x00b"):
        assert gate(bad, ctx.mine.id, primary_root=ctx.root / "uploads") is None, bad


@pytest.mark.parametrize(
    ("key", "ok"),
    [
        ("bim/{p}/m/original.ifc", True),
        ("geo_hub/overlays/{p}/r.png", True),
        ("bim/{p}/../other/original.ifc", False),
        ("bim/other/original.ifc", False),
        ("/bim/{p}/original.ifc", False),
        ("C:/bim/{p}/original.ifc", False),
        ("bim\\{p}\\..\\x", False),
        ("{p}", False),
        (None, False),
    ],
)
def test_a_storage_key_must_lie_below_the_project(key, ok) -> None:
    project = uuid.uuid4()
    assert storage.is_project_storage_key(key and key.format(p=project), project) is ok


def test_clients_cannot_name_the_file_of_a_bim_model() -> None:
    from app.modules.bim_hub.schemas import BIMModelCreate, BIMModelUpdate

    assert "canonical_file_path" not in BIMModelCreate.model_fields
    assert "canonical_file_path" not in BIMModelUpdate.model_fields


async def test_a_client_cannot_plant_the_thumbnail_path_of_a_boq_image(ctx) -> None:
    doc = await _document(ctx)
    await documents.DocumentService(ctx.session).update_document(
        doc.id, DocumentUpdate(metadata={"boq_image": {"thumb_path": str(ctx.secret)}, "note": "kept"})
    )
    await ctx.session.refresh(doc)
    assert "boq_image" not in doc.metadata_ and doc.metadata_["note"] == "kept"


async def test_a_planted_boq_image_path_reads_nothing(ctx) -> None:
    doc = await _document(ctx, file_path=str(ctx.secret), metadata_={"boq_image": {"thumb_path": str(ctx.secret)}})
    ctx.own.unlink()
    assert position_images.read_blob(doc, thumb=True) is None
    assert position_images.read_blob(doc, thumb=False) is None


async def test_deleting_rows_keeps_files_of_other_projects(ctx) -> None:
    svc = documents.DocumentService(ctx.session)
    doc = await _document(ctx, file_path=str(ctx.secret))
    await svc.delete_document(doc.id)
    photo = ProjectPhoto(project_id=ctx.mine.id, filename="p.png", file_path=str(ctx.own), preview_path=str(ctx.secret))
    sheet = Sheet(project_id=ctx.mine.id, page_number=1, document_id="d", thumbnail_path=str(ctx.secret))
    ctx.session.add_all([photo, sheet])
    await ctx.session.flush()
    await documents.PhotoService(ctx.session).delete_photo(photo.id)
    await documents.SheetService(ctx.session).delete_sheet(sheet.id)
    assert ctx.secret.exists()
    assert not ctx.own.exists()


# ── Recycle bin ──────────────────────────────────────────────────────────


def _bin_row(ctx, **payload) -> FileTrash:
    return FileTrash(
        project_id=ctx.mine.id,
        original_kind="document",
        original_id=str(uuid.uuid4()),
        canonical_name="plan.png",
        payload_json={"id": str(uuid.uuid4()), "name": "plan.png", "project_id": str(ctx.mine.id), **payload},
        trashed_at=datetime.now(UTC),
        retention_days=30,
        restore_token=uuid.uuid4().hex,
    )


def test_the_request_carries_no_snapshot() -> None:
    assert "payload" not in TrashSoftDeleteRequest.model_fields


async def test_a_row_of_another_project_cannot_be_binned(ctx) -> None:
    foreign = await _document(ctx, project_id=ctx.theirs.id, file_path=str(ctx.secret))
    body = TrashSoftDeleteRequest(project_id=ctx.mine.id, kind="document", original_id=str(foreign.id))
    with pytest.raises(HTTPException) as err:
        await soft_delete(body, ctx.session, str(ctx.owner.id), FileTrashService(ctx.session))
    assert err.value.status_code == 404
    assert await ctx.session.get(Document, foreign.id) is not None


@pytest.mark.parametrize("field", ["project_id", "file_path"])
async def test_a_snapshot_pointing_elsewhere_is_not_restored(ctx, field) -> None:
    value = str(ctx.theirs.id) if field == "project_id" else str(ctx.secret)
    row = _bin_row(ctx, **{field: value})
    ctx.session.add(row)
    await ctx.session.flush()
    with pytest.raises(HTTPException) as err:
        await FileTrashService(ctx.session).restore(row.id)
    assert err.value.status_code == 409


async def test_purging_keeps_files_of_other_projects(ctx) -> None:
    for path in (ctx.secret, ctx.own):
        row = _bin_row(ctx, file_path=str(path))
        row.trashed_at = datetime.now(UTC) - timedelta(days=31)
        ctx.session.add(row)
    await ctx.session.flush()
    assert await purge_expired_trash(ctx.session) == 2
    assert ctx.secret.exists()
    assert not ctx.own.exists()


async def test_purging_keeps_a_file_another_document_still_names(ctx) -> None:
    await _document(ctx)
    row = _bin_row(ctx, file_path=str(ctx.own))
    row.trashed_at = datetime.now(UTC) - timedelta(days=31)
    ctx.session.add(row)
    await ctx.session.flush()
    assert await purge_expired_trash(ctx.session) == 1
    assert ctx.own.exists()


# ── Folder grants ────────────────────────────────────────────────────────


async def _restrict_photos(ctx) -> None:
    team = Team(project_id=ctx.mine.id, name="Site")
    ctx.session.add(team)
    await ctx.session.flush()
    ctx.session.add(TeamMembership(team_id=team.id, user_id=ctx.member.id, role="member"))
    ctx.session.add(
        FolderPermission(
            project_id=ctx.mine.id,
            scope_kind="document",
            scope_path="photo",
            user_id=ctx.owner.id,
            role="owner",
            granted_by=ctx.owner.id,
        )
    )
    await ctx.session.flush()


async def test_a_bill_does_not_open_a_restricted_photo(ctx) -> None:
    await _restrict_photos(ctx)
    doc = await _document(ctx)
    with pytest.raises(HTTPException) as err:
        await position_images.require_usable_image(ctx.session, doc.id, ctx.member.id)
    assert err.value.status_code == 422
    await position_images.require_usable_image(ctx.session, doc.id, ctx.owner.id)
    assert await position_images.load_blobs(ctx.session, {doc.id}, thumb=False, user_id=ctx.member.id) == {}
    assert doc.id in await position_images.load_blobs(ctx.session, {doc.id}, thumb=False, user_id=ctx.owner.id)
    # An image uploaded on the bill itself stays part of the bill.
    doc.tags = [position_images.IMAGE_TAG]
    await ctx.session.flush()
    assert doc.id in await position_images.load_blobs(ctx.session, {doc.id}, thumb=False, user_id=ctx.member.id)


async def test_binning_a_document_needs_its_folder(ctx) -> None:
    await _restrict_photos(ctx)
    doc = await _document(ctx)
    body = TrashSoftDeleteRequest(project_id=ctx.mine.id, kind="document", original_id=str(doc.id))
    with pytest.raises(HTTPException) as err:
        await soft_delete(body, ctx.session, str(ctx.member.id), FileTrashService(ctx.session))
    assert err.value.status_code == 404
    assert await ctx.session.get(Document, doc.id) is not None


# ── Punch list, handover package, bundle import ──────────────────────────


def test_a_merge_keeps_uploaded_punch_photos_only() -> None:
    from app.modules.punchlist.router import _check_merged_photos

    current = ["punchlist/photos/a.jpg", "legacy/b.jpg"]
    _check_merged_photos(["legacy/b.jpg"], current)
    _check_merged_photos(["punchlist/photos/new.jpg"], current)
    for bad in ("/etc/passwd", "C:/x.png", "punchlist/photos/../../x.png", "punchlist/photos/x.png\n", {"a": 1}, 5):
        with pytest.raises(HTTPException) as err:
            _check_merged_photos([bad], current)
        assert err.value.status_code == 422


async def test_a_punch_photo_outside_the_project_is_skipped(ctx) -> None:
    from app.modules.punchlist.service import _resolve_photo_path

    assert _resolve_photo_path(str(ctx.secret), ctx.mine.id) is None
    assert _resolve_photo_path(str(ctx.own), ctx.mine.id) == ctx.own.resolve()


async def test_the_handover_package_carries_files_of_its_project_only(ctx) -> None:
    from app.modules.property_dev.service import _project_upload

    snag = ctx.root / "uploads" / "snag" / "photos" / "s.png"
    snag.parent.mkdir(parents=True)
    snag.write_bytes(_png())
    assert _project_upload(f"/uploads/{ctx.mine.id}/plan.png", ctx.mine.id) == ctx.own.resolve()
    assert _project_upload(f"/uploads/{ctx.theirs.id}/plan.png", ctx.mine.id) is None
    assert _project_upload(f"uploads/{ctx.theirs.id}/plan.png", ctx.mine.id, shared=("snag", "photos")) is None
    assert _project_upload("uploads/snag/photos/s.png", ctx.mine.id) is None
    assert _project_upload("uploads/snag/photos/s.png", ctx.mine.id, shared=("snag", "photos")) == snag.resolve()


def test_an_imported_photo_brings_no_preview_path() -> None:
    from app.modules.projects.bundle_import import _rewrite_paths_for_target

    row = {"id": str(uuid.uuid4()), "filename": "p.jpg", "file_path": "x", "preview_path": "/etc/passwd"}
    rows = _rewrite_paths_for_target("photos", [row], str(uuid.uuid4()), {})
    assert rows[0]["preview_path"] is None


async def test_an_overlay_cannot_name_a_blob_of_another_project(ctx) -> None:
    from app.modules.geo_hub.schemas import GeoRasterOverlayCreate
    from app.modules.geo_hub.service import GeoHubService

    body = GeoRasterOverlayCreate(
        project_id=ctx.mine.id, name="o", raster_blob_url=f"geo_hub/overlays/{ctx.theirs.id}/r.png"
    )
    with pytest.raises(HTTPException) as err:
        await GeoHubService(ctx.session).create_raster_overlay(
            body, payload={"sub": str(ctx.owner.id), "role": "admin"}
        )
    assert err.value.status_code == 422


async def test_an_indexed_photo_reads_files_of_its_project_only(ctx) -> None:
    from app.modules.documents.models import ProjectPhoto
    from app.modules.photos.service import resolve_photo_file

    def photo(path: str) -> ProjectPhoto:
        return ProjectPhoto(project_id=ctx.mine.id, filename="p.png", file_path=path, source_module="progress")

    assert resolve_photo_file(photo(f"{ctx.theirs.id}/plan.png")) is None
    assert resolve_photo_file(photo(f"{ctx.mine.id}/plan.png")) == ctx.own.resolve()


async def test_a_closeout_archive_carries_files_of_its_project_only(ctx) -> None:
    from app.modules.closeout.service import CloseoutService

    service = CloseoutService(ctx.session)
    slot = SimpleNamespace(slot_key="manuals")
    foreign = await _document(ctx, file_path=f"{ctx.theirs.id}/./plan.png")
    own = await _document(ctx, file_path=f"{ctx.mine.id}/plan.png")
    assert (await service._read_document_blob(foreign.id, slot))[1] is None
    assert (await service._read_document_blob(own.id, slot))[1] == ctx.own.read_bytes()
    absolute = await _document(ctx)
    assert (await service._read_document_blob(absolute.id, slot))[1] == ctx.own.read_bytes()
