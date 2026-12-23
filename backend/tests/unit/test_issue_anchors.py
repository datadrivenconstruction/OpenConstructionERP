"""Issue location anchors: resolution, conversions, carry-over and overlays.

DB-backed (``tests._pg.transactional_session``, rolled back on teardown) with the
FastAPI router mounted on a bare app and auth overridden to an admin who owns
the project, so ``verify_project_access`` passes for real.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.bim_hub.models import BIMElement, BIMModel
from app.modules.documents.models import Document
from app.modules.drawing_compare.models import DrawingComparison
from app.modules.issue_anchors import service as anchor_service
from app.modules.issue_anchors.router import router as anchors_router
from app.modules.issue_anchors.service import map_through_alignment, sheet_from_markup_geometry
from app.modules.issue_anchors.validators import register_issue_anchor_validation_rules
from app.modules.markups.models import Markup
from app.modules.markups.schemas import MarkupUpdate
from app.modules.markups.service import MarkupsService
from app.modules.ncr.models import NCR
from app.modules.plan_room.router import router as plan_room_router
from app.modules.projects.models import Project
from app.modules.punchlist.models import PunchItem
from app.modules.rfi.models import RFI
from app.modules.users.models import User
from tests._pg import transactional_session

# -- Pure helpers -------------------------------------------------------------


def test_markup_geometry_normalised_and_pdf_space() -> None:
    norm = sheet_from_markup_geometry(
        {"coord_space": "normalized", "points": [[0.1, 0.2], [0.3, 0.2], [0.3, 0.4]]},
        page_width=None,
        page_height=None,
    )
    assert norm is not None
    x, y, region = norm
    assert (x, y) == (0.2, 0.3)
    assert region == [[0.1, 0.2], [0.3, 0.2], [0.3, 0.4]]
    # PDF user space: origin bottom-left, needs the page size.
    pdf = sheet_from_markup_geometry(
        {"x": 100, "y": 600, "width": 100, "height": 100}, page_width=1000, page_height=800
    )
    assert pdf is not None
    assert pdf[0] == pytest.approx(0.15)
    assert pdf[1] == pytest.approx(1 - 650 / 800)
    # Without a page size PDF space cannot be placed; canvas pixels never can.
    assert sheet_from_markup_geometry({"points": [[100, 200]]}, page_width=None, page_height=None) is None
    assert (
        sheet_from_markup_geometry({"coord_space": "canvas", "points": [[1, 2]]}, page_width=9, page_height=9) is None
    )


def test_alignment_maps_normalised_points() -> None:
    # Shift by 100 PDF units right on a 1000 x 500 sheet.
    x, y, region = map_through_alignment(
        0.2, 0.5, [[0.1, 0.1], [0.2, 0.1], [0.2, 0.2]], matrix=[1, 0, 0, 1, 100, 0], width=1000, height=500
    )
    assert (x, y) == pytest.approx((0.3, 0.5))
    assert region[0] == pytest.approx([0.2, 0.1])


# -- Fixtures -----------------------------------------------------------------


@pytest_asyncio.fixture
async def db() -> AsyncIterator:
    register_issue_anchor_validation_rules()
    async with transactional_session() as s:
        yield s


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    seen: list[tuple[str, dict]] = []

    def _capture(_session, name, data=None, *, source_module=None):  # noqa: ANN001, ANN202
        seen.append((name, dict(data or {})))

    monkeypatch.setattr(anchor_service, "publish_after_commit", _capture)
    return seen


async def _owner_project(s) -> tuple[str, uuid.UUID]:
    user = User(email=f"u{uuid.uuid4().hex[:8]}@example.com", hashed_password="x")
    s.add(user)
    await s.flush()
    project = Project(name="Anchors", owner_id=user.id)
    s.add(project)
    await s.flush()
    return str(user.id), project.id


async def _doc(s, project_id: uuid.UUID, rev: str, *, parent: Document | None = None, current: bool = True) -> Document:
    doc = Document(
        project_id=project_id,
        name=f"A-101 rev {rev}.pdf",
        revision_code=rev,
        is_current_revision=current,
        parent_document_id=parent.id if parent else None,
        # Uploads are separate transactions in the product. Inside one, both rows get the same now() and
        # the chain order falls to the random id.
        created_at=datetime(2026, 1 if parent is None else 2, 1, tzinfo=UTC),
    )
    s.add(doc)
    await s.flush()
    return doc


def _app(s, caller: str) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(anchors_router, prefix="/v1/issue-anchors")
    app.include_router(plan_room_router, prefix="/v1/plan-room")

    async def _session():
        yield s

    async def _user() -> str:
        return caller

    async def _payload() -> dict:
        return {"sub": caller, "role": "admin", "permissions": []}

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user_id] = _user
    app.dependency_overrides[get_current_user_payload] = _payload
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


# -- Raising issues at a place --------------------------------------------------


@pytest.mark.asyncio
async def test_rfi_from_sheet_click_is_pinned_and_announced(db, events) -> None:
    caller, project_id = await _owner_project(db)
    doc = await _doc(db, project_id, "C01")
    async with _app(db, caller) as client:
        resp = await client.post(
            f"/v1/issue-anchors/projects/{project_id}/issues/",
            json={
                "kind": "rfi",
                "title": "Door width at grid B4?",
                "anchor": {
                    "origin": "sheet_click",
                    "sheet": {"document_id": str(doc.id), "page": 2, "x": 0.4, "y": 0.6},
                },
            },
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["kind"] == "rfi"
        assert body["anchor"]["sheet"]["revision_code"] == "C01"
        assert body["sheet_link"] == f"/plan-room?doc={doc.id}&page=2&pin=rfi:{body['id']}"
        rfi = await db.get(RFI, uuid.UUID(body["id"]))
        assert rfi.anchor_document_id == str(doc.id)
        assert rfi.linked_drawing_ids == [str(doc.id)]
        assert ("issues.anchor.created", "rfi") in [(n, d["kind"]) for n, d in events]

        overlays = await client.get(f"/v1/plan-room/{doc.id}/pages/2/overlays")
        pins = overlays.json()["pins"]
        assert [(p["kind"], p["x"], p["y"]) for p in pins] == [("rfi", 0.4, 0.6)]

        detail = await client.get(f"/v1/issue-anchors/records/rfi/{body['id']}")
        assert detail.json()["resolution"]["ok"] is True


@pytest.mark.asyncio
async def test_anchor_to_deleted_version_or_document_is_refused(db, events) -> None:
    caller, project_id = await _owner_project(db)
    doc = await _doc(db, project_id, "C01")
    async with _app(db, caller) as client:
        gone_version = await client.post(
            f"/v1/issue-anchors/projects/{project_id}/issues/",
            json={
                "kind": "punch",
                "title": "Crack",
                "anchor": {
                    "sheet": {"document_id": str(doc.id), "file_version_id": str(uuid.uuid4()), "x": 0.1, "y": 0.1}
                },
            },
        )
        assert gone_version.status_code == 422
        assert "issue_anchors.sheet_exists" in gone_version.text
        gone_doc = await client.post(
            f"/v1/issue-anchors/projects/{project_id}/issues/",
            json={
                "kind": "ncr",
                "title": "Crack",
                "anchor": {"sheet": {"document_id": str(uuid.uuid4()), "x": 0.1, "y": 0.1}},
            },
        )
        assert gone_doc.status_code == 422
    assert events == []


@pytest.mark.asyncio
async def test_ncr_from_markup_follows_the_markup(db, events) -> None:
    caller, project_id = await _owner_project(db)
    doc = await _doc(db, project_id, "C01")
    markup = Markup(
        project_id=project_id,
        document_id=str(doc.id),
        page=1,
        type="cloud",
        geometry={"coord_space": "normalized", "points": [[0.1, 0.1], [0.3, 0.1], [0.3, 0.3], [0.1, 0.3]]},
        author_id=caller,
        label="Honeycombing",
    )
    db.add(markup)
    await db.flush()
    async with _app(db, caller) as client:
        resp = await client.post(f"/v1/issue-anchors/markups/{markup.id}/issues/", json={"kind": "ncr"})
        assert resp.status_code == 201, resp.text
        body = resp.json()
    assert body["title"] == "Honeycombing"
    assert body["anchor"]["markup_id"] == str(markup.id)
    assert body["anchor"]["sheet"]["x"] == pytest.approx(0.2)
    await db.refresh(markup)
    assert markup.metadata_["linked_issues"] == [{"kind": "ncr", "id": body["id"]}]

    # Moving the markup moves the pin.
    await MarkupsService(db).update_markup(
        markup.id,
        MarkupUpdate(geometry={"coord_space": "normalized", "points": [[0.6, 0.6], [0.8, 0.6], [0.8, 0.8]]}),
    )
    ncr = await db.get(NCR, uuid.UUID(body["id"]))
    assert ncr.location_anchor["sheet"]["x"] == pytest.approx(0.7)
    assert ncr.location_anchor["sheet"]["y"] == pytest.approx(0.7)

    # Deleting the markup keeps the pin and drops the link.
    await MarkupsService(db).delete_markup(markup.id)
    await db.flush()
    assert "markup_id" not in ncr.location_anchor
    assert ncr.location_anchor["sheet"]["x"] == pytest.approx(0.7)
    assert [n for n, _ in events].count("issues.anchor.updated") == 2


# -- Carry-over to a newer revision ------------------------------------------------


@pytest.mark.asyncio
async def test_pins_carry_over_to_a_newer_revision(db, events) -> None:
    caller, project_id = await _owner_project(db)
    rev_a = await _doc(db, project_id, "A", current=False)
    rev_b = await _doc(db, project_id, "B", parent=rev_a)
    db.add(
        PunchItem(
            project_id=project_id,
            title="Missing sealant",
            document_id=str(rev_a.id),
            page=1,
            location_x=0.2,
            location_y=0.5,
            rework_cost_currency="EUR",
        )
    )
    await db.flush()
    async with _app(db, caller) as client:
        same = (await client.get(f"/v1/issue-anchors/documents/{rev_b.id}/pages/1/pins")).json()
        assert same["carried_over"] == 1 and same["unaligned"] == 1
        pin = same["pins"][0]
        assert pin["mapping"] == "unaligned"
        assert pin["raised_on_revision"] == "A"
        assert (pin["x"], pin["y"]) == (0.2, 0.5)

        db.add(
            DrawingComparison(
                project_id=project_id,
                source_kind="pdf",
                old_ref_id=str(rev_a.id),
                new_ref_id=str(rev_b.id),
                page_width=1000.0,
                page_height=500.0,
                alignment={"method": "manual", "matrix": [1, 0, 0, 1, 100, 0]},
            )
        )
        await db.flush()
        aligned = (await client.get(f"/v1/issue-anchors/documents/{rev_b.id}/pages/1/pins")).json()
        pin = aligned["pins"][0]
        assert pin["mapping"] == "aligned" and aligned["unaligned"] == 0
        assert pin["x"] == pytest.approx(0.3)

        # The old revision shows its own pin; filters narrow by kind and state.
        old = (await client.get(f"/v1/issue-anchors/documents/{rev_a.id}/pages/1/pins")).json()
        assert old["pins"][0]["mapping"] == "same"
        none = (await client.get(f"/v1/issue-anchors/documents/{rev_b.id}/pages/1/pins?kinds=rfi")).json()
        assert none["pins"] == []
        closed = (await client.get(f"/v1/issue-anchors/documents/{rev_b.id}/pages/1/pins?state=closed")).json()
        assert closed["pins"] == []


# -- Model anchors --------------------------------------------------------------


async def _model(db, project_id: uuid.UUID) -> BIMModel:
    model = BIMModel(project_id=project_id, name="tower.ifc", status="ready")
    db.add(model)
    await db.flush()
    for sid, lo in (("W-1", 0.0), ("W-2", 10.0)):
        db.add(
            BIMElement(
                model_id=model.id,
                stable_id=sid,
                element_type="Wall",
                bounding_box={"min_x": lo, "min_y": 0, "min_z": 0, "max_x": lo + 2, "max_y": 2, "max_z": 4},
            )
        )
    await db.flush()
    return model


@pytest.mark.asyncio
async def test_task_and_bcf_from_model_selection_show_as_markers(db, events) -> None:
    caller, project_id = await _owner_project(db)
    model = await _model(db, project_id)
    camera = {"position": {"x": 5, "y": 10, "z": 20}, "target": {"x": 5, "y": 0, "z": 0}}
    async with _app(db, caller) as client:
        missing = await client.post(
            f"/v1/issue-anchors/projects/{project_id}/issues/",
            json={
                "kind": "task",
                "title": "x",
                "anchor": {"model": {"bim_model_id": str(model.id), "element_stable_ids": ["nope"]}},
            },
        )
        assert missing.status_code == 422
        assert "issue_anchors.model_elements_exist" in missing.text

        task = await client.post(
            f"/v1/issue-anchors/projects/{project_id}/issues/",
            json={
                "kind": "task",
                "title": "Fix wall opening",
                "anchor": {
                    "origin": "model_selection",
                    "model": {"bim_model_id": str(model.id), "element_stable_ids": ["W-1", "W-2"], "camera": camera},
                },
            },
        )
        assert task.status_code == 201, task.text
        assert task.json()["model_link"] == f"/bim/{model.id}?issue=task:{task.json()['id']}"
        bcf = await client.post(
            f"/v1/issue-anchors/projects/{project_id}/issues/",
            json={
                "kind": "bcf",
                "title": "Clash at wall",
                "anchor": {"model": {"bim_model_id": str(model.id), "element_stable_ids": ["W-1"], "camera": camera}},
            },
        )
        assert bcf.status_code == 201, bcf.text

        markers = (await client.get(f"/v1/issue-anchors/models/{model.id}/markers")).json()["markers"]
        by_kind = {m["kind"]: m for m in markers}
        assert by_kind["task"]["centre"] == {"x": 6.0, "y": 1.0, "z": 2.0}
        assert len(by_kind["task"]["element_ids"]) == 2
        assert by_kind["task"]["camera"] == camera
        assert by_kind["bcf"]["centre"] == {"x": 1.0, "y": 1.0, "z": 2.0}

        # An element dropped from the model shows up in the resolution.
        w2 = next(m for m in markers if m["kind"] == "task")["element_ids"]
        el = await db.get(BIMElement, uuid.UUID(w2[1]))
        await db.delete(el)
        await db.flush()
        detail = (await client.get(f"/v1/issue-anchors/records/task/{task.json()['id']}")).json()
        assert detail["resolution"]["missing_element_ids"] == ["W-2"]
        assert detail["resolution"]["ok"] is True
        assert any(p["code"] == "elements_missing" for p in detail["resolution"]["problems"])


@pytest.mark.asyncio
async def test_pin_existing_record_and_unpin(db, events) -> None:
    caller, project_id = await _owner_project(db)
    doc = await _doc(db, project_id, "C01")
    rfi = RFI(
        project_id=project_id, rfi_number="RFI-001", subject="Slab edge", question="?", raised_by=uuid.UUID(caller)
    )
    db.add(rfi)
    await db.flush()
    async with _app(db, caller) as client:
        found = await client.get(
            f"/v1/issue-anchors/projects/{project_id}/records", params={"kinds": "rfi", "q": "slab"}
        )
        assert found.status_code == 200, found.text
        assert [(c["id"], c["anchored"]) for c in found.json()["items"]] == [(str(rfi.id), False)]
        none = await client.get(f"/v1/issue-anchors/projects/{project_id}/records", params={"q": "nothing-like-it"})
        assert none.json()["items"] == []
        put = await client.put(
            f"/v1/issue-anchors/records/rfi/{rfi.id}",
            json={"sheet": {"document_id": str(doc.id), "page": 1, "x": 0.5, "y": 0.5}},
        )
        assert put.status_code == 200, put.text
        assert rfi.anchor_document_id == str(doc.id)
        again = await client.get(f"/v1/issue-anchors/projects/{project_id}/records", params={"kinds": "rfi"})
        assert again.json()["items"][0]["anchored"] is True
        gone = await client.delete(f"/v1/issue-anchors/records/rfi/{rfi.id}")
        assert gone.status_code == 204
    assert rfi.anchor_document_id is None
    assert [n for n, _ in events] == ["issues.anchor.created", "issues.anchor.removed"]
