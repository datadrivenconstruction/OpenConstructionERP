"""Draft a site notice from photos: suggestions with confidence, human review, then a linked draft."""

from __future__ import annotations

import io
import json
import uuid
from collections.abc import AsyncIterator
from datetime import date

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.modules.projects.models  # noqa: F401
from app.modules.documents.models import ProjectPhoto
from app.modules.file_references.models import FileReference
from app.modules.locations.models import ProjectLocation
from app.modules.norms_registry import api as norms_api
from app.modules.norms_registry.schemas import ClauseIn, DocumentIn, PackIn
from app.modules.norms_registry.search import reset_trgm_probe
from app.modules.norms_registry.service import NormsRegistryService
from app.modules.photos.models import PhotoAISuggestion, PhotoSiteWalk, PhotoSiteWalkPoint
from app.modules.projects.models import Project
from app.modules.site_notices.photo_draft import PhotoDraftService, classify, norm_query, parse_ai
from app.modules.site_notices.schemas import PhotoDraftConfirm, PhotoDraftDecision, PhotoDraftRequest
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    reset_trgm_probe()
    async with transactional_session(disable_fks=True) as s:
        yield s
    reset_trgm_probe()


async def _setup(session: AsyncSession) -> tuple[str, Project, ProjectPhoto]:
    user = User(email=f"u{uuid.uuid4().hex[:8]}@photo.test", hashed_password="x", full_name="Site Engineer")
    session.add(user)
    await session.flush()
    project = Project(name="Tower", owner_id=user.id, status="active")
    session.add(project)
    await session.flush()
    session.add(ProjectLocation(project_id=project.id, code="L3", name="Level 3", kind="level"))
    photo = ProjectPhoto(
        project_id=project.id,
        filename="wall.jpg",
        file_path="photos/wall.jpg",
        caption="Crack in the core wall next to the lift",
        tags=["crack"],
        category="site",
        zone="L3",
        created_by=str(user.id),
    )
    session.add(photo)
    await NormsRegistryService(session).import_pack(
        PackIn(
            documents=[
                DocumentIn.model_validate(
                    {
                        "country": "GB",
                        "code": "BS TEST 1",
                        "title": "Concrete structures",
                        "language": "en",
                        "licence_mode": "full_text",
                        "clauses": [
                            ClauseIn(number="7.3", title="Crack control", text="The crack width shall be limited."),
                            ClauseIn(number="8.1", title="Anchorage", text="Bond of reinforcing bars."),
                        ],
                    }
                )
            ]
        ),
        str(user.id),
    )
    await session.flush()
    return str(user.id), project, photo


def test_classify_tags_beat_free_text_and_fall_back_to_general() -> None:
    table = {"crack": ["crack", "трещин"], "water": ["leak"]}
    assert classify(["crack"], ["small leak"], table) == [("crack", 0.7), ("water", 0.55)]
    assert classify([], ["Трещины в стене"], table) == [("crack", 0.55)]
    assert classify(["misc"], ["nothing"], table) == [("general", 0.3)]
    assert norm_query(["crack", "crack width", "crack"]) == 'crack or "crack width"'


def test_parse_ai_keeps_only_listed_categories_and_no_citations() -> None:
    got = parse_ai(
        {
            "defect": {"text": "Wide crack", "confidence": 80},
            "categories": [{"category": "crack", "confidence": 0.9}, {"category": "EN 1992 7.3", "confidence": 1}],
            "norms": ["EN 1992 7.3"],
        },
        {"crack", "water"},
    )
    assert got == {"description": ("Wide crack", 0.8), "categories": [("crack", 0.9)]}


@pytest.mark.asyncio
async def test_rules_flow_suggests_then_confirm_creates_linked_draft(session: AsyncSession) -> None:
    user_id, project, photo = await _setup(session)
    point = PhotoSiteWalkPoint(project_id=project.id, station="P1", x=0.5, y=0.5, photo_id=photo.id)
    walk = PhotoSiteWalk(project_id=project.id, title="Walk", route_key="R1", walk_date=date.today())
    session.add(walk)
    await session.flush()
    point.walk_id = walk.id
    session.add(point)
    await session.flush()

    async def no_provider(*_a):  # type: ignore[no-untyped-def]
        raise ValueError("no AI provider configured")

    svc = PhotoDraftService(session, caller=no_provider)
    proposal = await svc.suggest(
        PhotoDraftRequest(project_id=project.id, walk_point_ids=[point.id], preset="ISO"), user_id
    )
    assert proposal["source"] == "rules"
    assert proposal["photo_ids"] == [str(photo.id)]
    fields = {i["field"]: i for i in proposal["items"]}
    assert set(fields) >= {"description", "remark", "location", "norm"}
    assert fields["remark"]["value"]["category"] == "crack"
    assert fields["remark"]["confidence"] == 0.7
    assert fields["location"]["value"]["text"] == "L3 Level 3" and fields["location"]["confidence"] == 0.8
    norm = fields["norm"]
    assert 0 < norm["confidence"] <= 0.95
    stored = (await session.execute(select(PhotoAISuggestion).where(PhotoAISuggestion.photo_id == photo.id))).scalars()
    assert {s.status for s in stored} == {"pending"}

    decisions = [
        PhotoDraftDecision(suggestion_id=i["id"], action="accept")
        for i in proposal["items"]
        if i["field"] != "description"
    ]
    desc = fields["description"]
    decisions.append(PhotoDraftDecision(suggestion_id=desc["id"], action="edit", value={"text": "Crack at lift core"}))
    notice = await svc.confirm(
        PhotoDraftConfirm(project_id=project.id, batch=proposal["batch"], decisions=decisions), user_id
    )
    assert notice.status == "draft" and notice.subject == "Crack at lift core"
    remark = notice.remarks[0]
    assert remark.description.startswith("Crack at lift core")
    assert remark.location == "L3 Level 3"
    assert remark.norm_source == "registry"
    assert remark.norm_ref == await norms_api.cite(session, uuid.UUID(norm["value"]["clause_id"]))
    assert notice.metadata_["from_photos"]["photo_ids"] == [str(photo.id)]

    refs = (
        (
            await session.execute(
                select(FileReference).where(
                    FileReference.target_type == "site_notice", FileReference.target_id == str(notice.id)
                )
            )
        )
        .scalars()
        .all()
    )
    assert [(r.file_kind, r.file_id, r.relation) for r in refs] == [("photo", str(photo.id), "source_photo")]
    links = await norms_api.clause_links(session, "instruction", notice.id)
    assert [str(link["clause_id"]) for link in links] == [norm["value"]["clause_id"]]
    await session.refresh(point)
    assert point.issues[-1]["kind"] == "site_notice" and point.issues[-1]["id"] == str(notice.id)

    with pytest.raises(Exception) as again:
        await svc.confirm(
            PhotoDraftConfirm(project_id=project.id, batch=proposal["batch"], decisions=decisions), user_id
        )
    assert getattr(again.value, "status_code", None) == 409


@pytest.mark.asyncio
async def test_ai_flow_uses_model_categories_and_rejected_items_stay_out(
    session: AsyncSession, tmp_path, monkeypatch
) -> None:
    from PIL import Image

    user_id, project, photo = await _setup(session)
    img = tmp_path / "wall.jpg"
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), (90, 90, 90)).save(buf, format="JPEG")
    img.write_bytes(buf.getvalue())
    monkeypatch.setattr("app.modules.photos.service.resolve_photo_file", lambda _p: img)
    seen: list[str] = []

    async def model(_s, _u, prompt, image_b64):  # type: ignore[no-untyped-def]
        seen.append(prompt)
        assert image_b64
        reply = {
            "defect": {"text": "Water is leaking through the slab joint.", "confidence": 0.82},
            "categories": [{"category": "water", "confidence": 0.77}, {"category": "made_up", "confidence": 1}],
        }
        return json.dumps(reply), "test-provider", "test-model"

    svc = PhotoDraftService(session, caller=model)
    proposal = await svc.suggest(PhotoDraftRequest(project_id=project.id, photo_ids=[photo.id], preset="ISO"), user_id)
    assert seen and "Do not cite" in seen[0]
    assert proposal["source"] == "ai" and proposal["provider"] == "test-provider"
    by_field: dict[str, list[dict]] = {}
    for item in proposal["items"]:
        by_field.setdefault(item["field"], []).append(item)
    assert by_field["description"][0]["confidence"] == 0.82
    assert [r["value"]["category"] for r in by_field["remark"]] == ["water"]
    assert all(n["source"] == "registry" for n in by_field.get("norm", []))

    keep = by_field["remark"][0]
    notice = await svc.confirm(
        PhotoDraftConfirm(
            project_id=project.id,
            batch=proposal["batch"],
            decisions=[PhotoDraftDecision(suggestion_id=keep["id"], action="accept")],
            kind="defect_notice",
        ),
        user_id,
    )
    assert notice.kind == "defect_notice"
    assert len(notice.remarks) == 1 and notice.remarks[0].norm_source == "free"
    rows = (await session.execute(select(PhotoAISuggestion).where(PhotoAISuggestion.photo_id == photo.id))).scalars()
    statuses = {str(r.id): r.status for r in rows}
    assert statuses[keep["id"]] == "accepted"
    assert statuses[by_field["description"][0]["id"]] == "rejected"


@pytest.mark.asyncio
async def test_photo_of_another_project_is_refused(session: AsyncSession) -> None:
    user_id, project, _photo = await _setup(session)
    other = Project(name="Other", owner_id=uuid.UUID(user_id), status="active")
    session.add(other)
    await session.flush()
    stranger = ProjectPhoto(project_id=other.id, filename="x.jpg", file_path="photos/x.jpg", created_by=user_id)
    session.add(stranger)
    await session.flush()
    with pytest.raises(Exception) as err:
        await PhotoDraftService(session).suggest(
            PhotoDraftRequest(project_id=project.id, photo_ids=[stranger.id], use_ai=False), user_id
        )
    assert getattr(err.value, "status_code", None) == 404


def test_every_preset_has_photo_remark_wording_in_its_language() -> None:
    from app.core.site_notice_presets import all_presets, photo_categories, photo_remark

    for preset in all_presets():
        for category in [*photo_categories(), "general", "unknown"]:
            tpl = photo_remark(preset["code"], category)
            assert tpl["description"] and tpl["required_action"], (preset["code"], category)
    assert photo_remark("DE", "crack")["description"].startswith("Riss")
    assert photo_remark("KZ", "crack")["description"] == photo_remark("RU", "crack")["description"]
