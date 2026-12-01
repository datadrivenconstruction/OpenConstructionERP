# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Federation coordination workspace: versions, pins, updates, alignment, permissions."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.bim_hub.federation_workspace import (
    FederationWorkspaceService,
    chain_tip,
    compute_alignment,
)
from app.modules.bim_hub.federation_workspace_router import workspace_router
from app.modules.bim_hub.federation_workspace_schemas import FederationMemberPatch
from app.modules.bim_hub.models import BIMFederation, BIMFederationModel, BIMModel
from tests._pg import transactional_session


def _model(project_id, name, *, version="1", parent=None, status="ready", age_min=0, bbox=None) -> BIMModel:
    m = BIMModel(
        id=uuid.uuid4(),
        project_id=project_id,
        name=name,
        discipline="arch",
        version=version,
        status=status,
        parent_model_id=parent,
        bounding_box=bbox,
    )
    m.created_at = datetime.now(UTC) + timedelta(minutes=age_min)
    return m


@pytest_asyncio.fixture
async def ctx() -> dict:
    async with transactional_session() as s:
        from app.modules.projects.models import Project
        from app.modules.users.models import User

        owner = User(id=uuid.uuid4(), email=f"o-{uuid.uuid4().hex[:6]}@test.io", hashed_password="x", full_name="O")
        s.add(owner)
        await s.flush()
        project = Project(id=uuid.uuid4(), name="P", owner_id=owner.id, currency="EUR")
        s.add(project)
        await s.flush()
        fed = BIMFederation(id=uuid.uuid4(), project_id=project.id, name="Coordination")
        s.add(fed)
        await s.commit()
        yield {"s": s, "project": project.id, "fed": fed.id, "owner": str(owner.id)}


async def _member(s: AsyncSession, fed_id, model: BIMModel, **kw) -> BIMFederationModel:
    s.add(model)
    await s.flush()
    row = BIMFederationModel(federation_id=fed_id, bim_model_id=model.id, discipline="arch", **kw)
    s.add(row)
    await s.commit()
    return row


# ── Pure helpers ────────────────────────────────────────────────────────────


def test_chain_tip_picks_newest_ready_descendant() -> None:
    pid = uuid.uuid4()
    v1 = _model(pid, "A")
    v2 = _model(pid, "A", version="2", parent=v1.id, age_min=1)
    v3 = _model(pid, "A", version="3", parent=v2.id, age_min=2)
    v4_bad = _model(pid, "A", version="4", parent=v3.id, status="processing", age_min=3)
    other = _model(pid, "B", age_min=9)
    tip = chain_tip(v1.id, [v1, v2, v3, v4_bad, other])
    assert tip is not None and tip.id == v3.id
    assert chain_tip(v3.id, [v1, v2, v3, v4_bad]) is None


def test_alignment_flags_far_unit_outlier_and_detached() -> None:
    fid = uuid.uuid4()
    box = lambda x0, x1: {"min": {"x": x0, "y": 0, "z": 0}, "max": {"x": x1, "y": 20, "z": 10}}  # noqa: E731
    ids = [uuid.uuid4() for _ in range(4)]
    rows = [
        (ids[0], "arch", "arch", box(0, 30)),
        (ids[1], "struct", "struct", box(0, 30)),
        (ids[2], "mep-mm", "mep", box(0, 30_000)),  # authored in mm
        (ids[3], "survey", "civil", box(900_000, 900_030)),
    ]
    report = compute_alignment(fid, {}, rows)
    by = {m.bim_model_id: m for m in report.members}
    assert report.state == "warning"
    assert by[ids[0]].flags == [] and by[ids[1]].flags == []
    assert "far_from_origin" in by[ids[3]].flags and "detached" in by[ids[3]].flags
    assert "far_from_origin" in by[ids[2]].flags or "size_outlier" in by[ids[2]].flags


def test_alignment_clean_and_unknown() -> None:
    fid = uuid.uuid4()
    a, b = uuid.uuid4(), uuid.uuid4()
    box = {"min_x": 0, "min_y": 0, "min_z": 0, "max_x": 10, "max_y": 10, "max_z": 10}
    assert compute_alignment(fid, {}, [(a, "a", "arch", box), (b, "b", "mep", box)]).state == "aligned"
    assert compute_alignment(fid, {}, [(a, "a", "arch", None)]).state == "unknown"


# ── Service ─────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_member_patch_and_version_roundtrip(ctx) -> None:
    s, fed = ctx["s"], ctx["fed"]
    m1 = _model(ctx["project"], "Arch")
    m2 = _model(ctx["project"], "MEP")
    await _member(s, fed, m1)
    await _member(s, fed, m2)
    svc = FederationWorkspaceService(s)

    row = await svc.update_member(
        fed, m1.id, FederationMemberPatch(opacity=0.4, color_hint="#112233", pin_mode="latest", visible=False)
    )
    assert (row.opacity, row.color_hint, row.pin_mode, row.visible) == (0.4, "#112233", "latest", False)

    v1 = await svc.save_version(fed, "baseline", None, ctx["owner"])
    assert v1.version_number == 1
    comp = {e["bim_model_id"]: e for e in v1.composition["members"]}
    assert comp[str(m1.id)]["opacity"] == 0.4 and comp[str(m1.id)]["model_version"] == "1"

    await svc.update_member(fed, m1.id, FederationMemberPatch(opacity=1.0, visible=True))
    v2 = await svc.save_version(fed, None, "second", ctx["owner"])
    assert v2.version_number == 2
    assert [v.version_number for v in await svc.list_versions(fed)] == [2, 1]

    await svc.restore_version(fed, 1, ctx["owner"])
    restored = await svc._member(fed, m1.id)
    assert restored.opacity == 0.4 and restored.visible is False
    # restore is itself recorded
    assert (await svc.list_versions(fed))[0].version_number == 3
    with pytest.raises(HTTPException) as exc:
        await svc.get_version(fed, 99)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_updates_and_switch_keep_issue_context(ctx) -> None:
    s, fed, pid = ctx["s"], ctx["fed"], ctx["project"]
    v1 = _model(pid, "Struct")
    await _member(s, fed, v1)
    svc = FederationWorkspaceService(s)
    assert (await svc.compute_updates(fed)).updates == []

    before = await svc.get_context(fed)  # what an issue raised now records
    v2 = _model(pid, "Struct", version="2", parent=v1.id, age_min=5)
    s.add(v2)
    await s.commit()

    updates = (await svc.compute_updates(fed)).updates
    assert len(updates) == 1 and updates[0].target_model_id == v2.id and updates[0].source == "model_chain"

    await svc.switch_member(fed, v1.id, None, ctx["owner"])
    member = await svc._member(fed, v2.id)
    assert member.bim_model_id == v2.id
    assert (await svc.compute_updates(fed)).updates == []
    after = await svc.get_context(fed)
    assert after.federation_version == before.federation_version + 1
    # the context captured before the switch still names the original version
    assert before.models[0].model_id == v1.id and before.models[0].model_version == "1"
    assert after.models[0].model_id == v2.id and after.models[0].model_version == "2"


@pytest.mark.asyncio
async def test_switch_conflicts(ctx) -> None:
    s, fed, pid = ctx["s"], ctx["fed"], ctx["project"]
    v1 = _model(pid, "A")
    v2 = _model(pid, "A", version="2", parent=v1.id, age_min=1)
    await _member(s, fed, v1)
    await _member(s, fed, v2)
    svc = FederationWorkspaceService(s)
    with pytest.raises(HTTPException) as dup:
        await svc.switch_member(fed, v1.id, v2.id, ctx["owner"])
    assert dup.value.status_code == 409
    notready = _model(pid, "A", version="3", parent=v2.id, status="processing")
    s.add(notready)
    await s.commit()
    with pytest.raises(HTTPException) as nr:
        await svc.switch_member(fed, v2.id, notready.id, ctx["owner"])
    assert nr.value.status_code == 409


@pytest.mark.asyncio
async def test_cde_revision_notice_and_latest_autoswitch(ctx) -> None:
    from app.modules.cde.models import DocumentContainer, DocumentRevision
    from app.modules.documents.models import Document

    s, fed, pid = ctx["s"], ctx["fed"], ctx["project"]
    old = _model(pid, "MEP")
    new = _model(pid, "MEP", version="2", parent=old.id, age_min=2)
    s.add(new)
    pinned_row = await _member(s, fed, old)

    def doc_for(model: BIMModel) -> Document:
        return Document(
            project_id=pid,
            name=f"{model.name}.ifc",
            metadata_={"source_module": "bim_hub", "source_id": str(model.id)},
        )

    d_old, d_new = doc_for(old), doc_for(new)
    s.add_all([d_old, d_new])
    container = DocumentContainer(project_id=pid, container_code="P-MEP-001", title="MEP model", cde_state="published")
    s.add(container)
    await s.flush()
    r1 = DocumentRevision(
        container_id=container.id, revision_code="C01", revision_number=1, file_name="m.ifc", document_id=str(d_old.id)
    )
    r2 = DocumentRevision(
        container_id=container.id, revision_code="C02", revision_number=2, file_name="m.ifc", document_id=str(d_new.id)
    )
    s.add_all([r1, r2])
    await s.commit()

    svc = FederationWorkspaceService(s)
    # members created later pick the link up from the document chain
    assert await svc.autolink_cde(fed) == 1
    await s.refresh(pinned_row)
    assert pinned_row.cde_container_id == container.id and pinned_row.cde_revision_code in {"C01", "C02"}
    pinned_row.cde_revision_id, pinned_row.cde_revision_code = r1.id, "C01"
    await s.commit()

    # pinned: only a notice, nothing moves
    touched = await svc.note_cde_revision(container.id, r2.id, "C02")
    assert [t[2] for t in touched] == [False]
    await s.commit()
    await s.refresh(pinned_row)
    assert pinned_row.bim_model_id == old.id and pinned_row.update_notice["revision_code"] == "C02"
    upd = (await svc.compute_updates(fed)).updates[0]
    assert upd.source == "cde_revision" and upd.target_model_id == new.id and upd.cde_revision_code == "C02"

    # latest: switches itself
    pinned_row.update_notice = None
    pinned_row.pin_mode = "latest"
    await s.commit()
    touched = await svc.note_cde_revision(container.id, r2.id, "C02")
    assert [t[2] for t in touched] == [True]
    await s.commit()
    await s.refresh(pinned_row)
    assert pinned_row.bim_model_id == new.id and pinned_row.update_notice is None


@pytest.mark.asyncio
async def test_revision_without_converted_model_is_notice_only(ctx) -> None:
    from app.modules.cde.models import DocumentContainer, DocumentRevision

    s, fed, pid = ctx["s"], ctx["fed"], ctx["project"]
    row = await _member(s, fed, _model(pid, "Civil"))
    container = DocumentContainer(project_id=pid, container_code="P-CIV-001", title="Civil", cde_state="published")
    s.add(container)
    await s.flush()
    rev = DocumentRevision(container_id=container.id, revision_code="C02", revision_number=2, file_name="c.ifc")
    s.add(rev)
    row.cde_container_id = container.id
    await s.commit()
    svc = FederationWorkspaceService(s)
    await svc.note_cde_revision(container.id, rev.id, "C02")
    upd = (await svc.compute_updates(fed)).updates[0]
    assert upd.target_model_id is None and upd.cde_revision_code == "C02"
    with pytest.raises(HTTPException) as exc:
        await svc.switch_member(fed, row.bim_model_id, None, ctx["owner"])
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_clash_run_needs_two_visible_ready_members(ctx) -> None:
    from app.modules.bim_hub.federation_workspace_schemas import FederationClashRunCreate

    s, fed, pid = ctx["s"], ctx["fed"], ctx["project"]
    await _member(s, fed, _model(pid, "Only"))
    with pytest.raises(HTTPException) as exc:
        await FederationWorkspaceService(s).run_clash(fed, FederationClashRunCreate(), ctx["owner"])
    assert exc.value.status_code == 422


# ── Permissions ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_viewer_reads_editor_writes() -> None:
    from app.dependencies import RequirePermission
    from app.modules.bim_hub.permissions import register_bim_hub_permissions
    from app.modules.clash.permissions import register_clash_permissions

    register_bim_hub_permissions()
    register_clash_permissions()
    needed: dict[tuple[str, str], str] = {}
    for route in workspace_router.routes:
        for dep in getattr(route, "dependencies", []):
            call = dep.dependency
            if isinstance(call, RequirePermission):
                for method in route.methods or []:
                    needed[(method, route.path)] = call.permission
    assert needed, "workspace routes carry no permission gates"
    for (method, path), perm in needed.items():
        viewer_ok = True
        try:
            await RequirePermission(perm)({"role": "viewer", "permissions": []})
        except HTTPException:
            viewer_ok = False
        editor_ok = True
        try:
            await RequirePermission(perm)({"role": "editor", "permissions": []})
        except HTTPException:
            editor_ok = False
        if method == "GET":
            assert viewer_ok, f"viewer must read {path}"
        else:
            assert not viewer_ok, f"viewer must not {method} {path}"
            assert editor_ok, f"editor must {method} {path}"
