# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Federation coordination workspace: versions, pins, updates, alignment, clash.

The pure helpers (``chain_tip``, ``compute_alignment``, ``build_composition``)
carry the decisions and need no database. :class:`FederationWorkspaceService`
adds the persistence around them.

How a model version relates to a CDE revision: the BIM upload cross-links a
Documents hub record (``metadata.source_module == "bim_hub"``,
``metadata.source_id`` = model id) and a CDE container revision links that same
document (``DocumentRevision.document_id``). A member therefore stores the
container + revision it was converted from, and a newly published revision is
mapped back to a model through the document it carries. When no model has been
converted from the new revision the member only shows a notice; there is no
target to switch to until one exists.
"""

from __future__ import annotations

import logging
import math
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.sql_json import json_path_text
from app.modules.bim_hub.federation_workspace_schemas import (
    FederationAlignmentMember,
    FederationAlignmentResponse,
    FederationClashRunCreate,
    FederationContext,
    FederationContextModel,
    FederationMemberPatch,
    FederationMemberUpdate,
    FederationUpdatesResponse,
    FederationVersionDetail,
    FederationVersionSummary,
)
from app.modules.bim_hub.models import BIMFederation, BIMFederationModel, BIMFederationVersion, BIMModel

logger = logging.getLogger(__name__)

READY_STATUSES = frozenset({"ready", "complete", "completed", "done"})

# A member whose box centre sits further than this from the shared origin is
# almost certainly authored in a survey / georeferenced frame the others lack.
FAR_FROM_ORIGIN_M = 5_000.0
# Linear size ratio between the largest and a member beyond which a unit
# mismatch (mm authored as m) is the likelier explanation than a real model.
SIZE_OUTLIER_RATIO = 200.0

Vec = tuple[float, float, float]


# ── Pure helpers ────────────────────────────────────────────────────────────


def is_ready(model: BIMModel | None) -> bool:
    return model is not None and (model.status or "").strip().lower() in READY_STATUSES


def chain_tip(start_id: uuid.UUID, models: list[BIMModel]) -> BIMModel | None:
    """Newest ready descendant of ``start_id`` in the ``parent_model_id`` chain.

    Returns ``None`` when the model has no ready newer version. Newest means
    the latest ``created_at``; ties fall back to the id for determinism.
    """
    children: dict[uuid.UUID, list[BIMModel]] = defaultdict(list)
    for m in models:
        if m.parent_model_id is not None:
            children[m.parent_model_id].append(m)
    best: BIMModel | None = None
    seen: set[uuid.UUID] = {start_id}
    stack = list(children.get(start_id, []))
    while stack:
        cur = stack.pop()
        if cur.id in seen:
            continue
        seen.add(cur.id)
        stack.extend(children.get(cur.id, []))
        if not is_ready(cur):
            continue
        key = (cur.created_at, str(cur.id))
        if best is None or key > (best.created_at, str(best.id)):
            best = cur
    return best


def _bbox(raw: Any) -> tuple[Vec, Vec] | None:
    """Read a model bounding box in either stored shape; ``None`` if unusable."""
    if not isinstance(raw, dict):
        return None
    try:
        if isinstance(raw.get("min"), dict) and isinstance(raw.get("max"), dict):
            lo = (float(raw["min"]["x"]), float(raw["min"]["y"]), float(raw["min"]["z"]))
            hi = (float(raw["max"]["x"]), float(raw["max"]["y"]), float(raw["max"]["z"]))
        else:
            lo = (float(raw["min_x"]), float(raw["min_y"]), float(raw["min_z"]))
            hi = (float(raw["max_x"]), float(raw["max_y"]), float(raw["max_z"]))
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (*lo, *hi)):
        return None
    if any(h < lo_ for lo_, h in zip(lo, hi, strict=True)):
        return None
    return lo, hi


def _overlap(a: tuple[Vec, Vec], b: tuple[Vec, Vec]) -> bool:
    return all(a[0][i] <= b[1][i] and b[0][i] <= a[1][i] for i in range(3))


def compute_alignment(
    federation_id: uuid.UUID,
    origin_offset: dict[str, Any],
    members: list[tuple[uuid.UUID, str, str, Any]],
) -> FederationAlignmentResponse:
    """Check that the member boxes share one origin and one unit scale.

    ``members`` is ``(model_id, name, discipline, bounding_box)``. Flags:
    ``no_bbox`` (cannot judge), ``far_from_origin`` (box centre beyond
    :data:`FAR_FROM_ORIGIN_M` after the shared offset), ``size_outlier`` (linear
    size off by :data:`SIZE_OUTLIER_RATIO` from the median member, a unit
    hint), ``detached`` (box touches no other member's box).
    """
    ox = float(origin_offset.get("x", 0) or 0)
    oy = float(origin_offset.get("y", 0) or 0)
    oz = float(origin_offset.get("z", 0) or 0)
    boxes: dict[uuid.UUID, tuple[Vec, Vec]] = {}
    for model_id, _name, _disc, raw in members:
        box = _bbox(raw)
        if box is not None:
            lo, hi = box
            boxes[model_id] = (
                (lo[0] + ox, lo[1] + oy, lo[2] + oz),
                (hi[0] + ox, hi[1] + oy, hi[2] + oz),
            )

    def extent(box: tuple[Vec, Vec]) -> float:
        return math.sqrt(sum((box[1][i] - box[0][i]) ** 2 for i in range(3)))

    sizes = sorted(extent(b) for b in boxes.values())
    median = sizes[len(sizes) // 2] if sizes else 0.0
    out: list[FederationAlignmentMember] = []
    any_flag = False
    for model_id, name, disc, _raw in members:
        box = boxes.get(model_id)
        if box is None:
            out.append(
                FederationAlignmentMember(bim_model_id=model_id, model_name=name, discipline=disc, flags=["no_bbox"])
            )
            continue
        centre = tuple((box[0][i] + box[1][i]) / 2 for i in range(3))
        size = tuple(box[1][i] - box[0][i] for i in range(3))
        dist = math.sqrt(sum(c * c for c in centre))
        flags: list[Any] = []
        if dist > FAR_FROM_ORIGIN_M:
            flags.append("far_from_origin")
        e = extent(box)
        if len(boxes) > 1 and median > 0 and (e <= 0 or max(e / median, median / e) > SIZE_OUTLIER_RATIO):
            flags.append("size_outlier")
        if len(boxes) > 1 and not any(_overlap(box, other) for oid, other in boxes.items() if oid != model_id):
            flags.append("detached")
        any_flag = any_flag or bool(flags)
        out.append(
            FederationAlignmentMember(
                bim_model_id=model_id,
                model_name=name,
                discipline=disc,
                centre=dict(zip("xyz", centre, strict=True)),
                size=dict(zip("xyz", size, strict=True)),
                offset_from_set_m=round(dist, 3),
                flags=flags,
            )
        )
    if not boxes:
        state = "unknown"
    else:
        state = "warning" if any_flag or any("no_bbox" in m.flags for m in out) else "aligned"
    return FederationAlignmentResponse(
        federation_id=federation_id, state=state, origin_offset=dict(origin_offset or {}), members=out
    )


def member_composition(member: BIMFederationModel, model: BIMModel | None) -> dict[str, Any]:
    """Frozen description of one member for a saved version."""
    return {
        "bim_model_id": str(member.bim_model_id),
        "model_name": model.name if model else "",
        "model_version": model.version if model else None,
        "discipline": member.discipline,
        "color_hint": member.color_hint,
        "visible": member.visible,
        "opacity": member.opacity if member.opacity is not None else 1.0,
        "z_order": member.z_order,
        "pin_mode": member.pin_mode or "pinned",
        "cde_container_id": str(member.cde_container_id) if member.cde_container_id else None,
        "cde_revision_id": str(member.cde_revision_id) if member.cde_revision_id else None,
        "cde_revision_code": member.cde_revision_code,
    }


def build_composition(
    federation: BIMFederation, members: list[BIMFederationModel], models: dict[uuid.UUID, BIMModel]
) -> dict[str, Any]:
    ordered = sorted(members, key=lambda m: (m.z_order, str(m.id)))
    return {
        "origin_offset": dict(federation.origin_offset or {}),
        "shared_units": federation.shared_units,
        "members": [member_composition(m, models.get(m.bim_model_id)) for m in ordered],
    }


def build_context(
    federation: BIMFederation,
    members: list[BIMFederationModel],
    models: dict[uuid.UUID, BIMModel],
    *,
    only_visible: bool = True,
) -> FederationContext:
    """What an issue or clash run records about the models it looked at."""
    chosen = [m for m in members if m.visible or not only_visible]
    chosen.sort(key=lambda m: (m.z_order, str(m.id)))
    out: list[FederationContextModel] = []
    for m in chosen:
        model = models.get(m.bim_model_id)
        out.append(
            FederationContextModel(
                model_id=m.bim_model_id,
                model_name=model.name if model else "",
                model_version=model.version if model else None,
                discipline=m.discipline,
                cde_revision_id=m.cde_revision_id,
                cde_revision_code=m.cde_revision_code,
            )
        )
    return FederationContext(
        federation_id=federation.id,
        federation_name=federation.name,
        federation_version=federation.version_number or 0,
        captured_at=datetime.now(UTC),
        models=out,
    )


# ── CDE link resolution ─────────────────────────────────────────────────────


async def cde_link_for_model(session: AsyncSession, model: BIMModel) -> dict[str, Any] | None:
    """Container + revision the model's source document is filed under, if any."""
    from app.modules.cde.models import DocumentContainer, DocumentRevision
    from app.modules.documents.models import Document

    doc_ids = (
        (
            await session.execute(
                select(Document.id).where(
                    Document.project_id == model.project_id,
                    json_path_text(Document.metadata_, "$.source_id") == str(model.id),
                )
            )
        )
        .scalars()
        .all()
    )
    if not doc_ids:
        return None
    rev = (
        await session.execute(
            select(DocumentRevision)
            .where(DocumentRevision.document_id.in_([str(d) for d in doc_ids]))
            .order_by(DocumentRevision.revision_number.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if rev is None:
        return None
    container = await session.get(DocumentContainer, rev.container_id)
    if container is None:
        return None
    return {"container_id": container.id, "revision_id": rev.id, "revision_code": rev.revision_code}


async def model_for_revision(session: AsyncSession, revision: Any) -> BIMModel | None:
    """The BIM model converted from the file a CDE revision carries, if any."""
    from app.modules.documents.models import Document

    if not revision.document_id:
        return None
    try:
        doc = await session.get(Document, uuid.UUID(str(revision.document_id)))
    except (ValueError, TypeError):
        return None
    meta = (doc.metadata_ or {}) if doc is not None else {}
    if meta.get("source_module") != "bim_hub":
        return None
    try:
        return await session.get(BIMModel, uuid.UUID(str(meta.get("source_id"))))
    except (ValueError, TypeError):
        return None


# ── Service ─────────────────────────────────────────────────────────────────


class FederationWorkspaceService:
    """Versions, member edits, update detection, alignment and clash for one federation."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # -- loading ----------------------------------------------------------

    async def _federation(self, federation_id: uuid.UUID) -> BIMFederation:
        federation = await self.session.get(BIMFederation, federation_id)
        if federation is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Federation not found")
        return federation

    async def _members(self, federation_id: uuid.UUID) -> list[BIMFederationModel]:
        rows = await self.session.execute(
            select(BIMFederationModel).where(BIMFederationModel.federation_id == federation_id)
        )
        return list(rows.scalars().all())

    async def _models(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, BIMModel]:
        if not ids:
            return {}
        rows = await self.session.execute(select(BIMModel).where(BIMModel.id.in_(ids)))
        return {m.id: m for m in rows.scalars().all()}

    async def _project_models(self, project_id: uuid.UUID) -> list[BIMModel]:
        rows = await self.session.execute(select(BIMModel).where(BIMModel.project_id == project_id))
        return list(rows.scalars().all())

    async def _member(self, federation_id: uuid.UUID, model_id: uuid.UUID) -> BIMFederationModel:
        row = (
            await self.session.execute(
                select(BIMFederationModel).where(
                    BIMFederationModel.federation_id == federation_id,
                    BIMFederationModel.bim_model_id == model_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Federation member not found")
        return row

    # -- member edit ------------------------------------------------------

    async def update_member(
        self, federation_id: uuid.UUID, model_id: uuid.UUID, patch: FederationMemberPatch
    ) -> BIMFederationModel:
        await self._federation(federation_id)
        member = await self._member(federation_id, model_id)
        for key, value in patch.model_dump(exclude_unset=True).items():
            setattr(member, key, value)
        if member.cde_container_id is not None and member.cde_revision_id is None:
            await self._fill_cde_link(member)
        await self.session.flush()
        return member

    async def _fill_cde_link(self, member: BIMFederationModel) -> None:
        model = await self.session.get(BIMModel, member.bim_model_id)
        link = await cde_link_for_model(self.session, model) if model else None
        if link and link["container_id"] == member.cde_container_id:
            member.cde_revision_id = link["revision_id"]
            member.cde_revision_code = link["revision_code"]

    async def autolink_cde(self, federation_id: uuid.UUID) -> int:
        """Fill the CDE container/revision of members whose model is filed in the CDE."""
        n = 0
        for member in await self._members(federation_id):
            if member.cde_container_id is not None:
                continue
            model = await self.session.get(BIMModel, member.bim_model_id)
            link = await cde_link_for_model(self.session, model) if model else None
            if link:
                member.cde_container_id = link["container_id"]
                member.cde_revision_id = link["revision_id"]
                member.cde_revision_code = link["revision_code"]
                n += 1
        await self.session.flush()
        return n

    # -- versions ---------------------------------------------------------

    async def save_version(
        self, federation_id: uuid.UUID, label: str | None, note: str | None, user_id: str | None
    ) -> BIMFederationVersion:
        federation = await self._federation(federation_id)
        members = await self._members(federation_id)
        models = await self._models([m.bim_model_id for m in members])
        number = (federation.version_number or 0) + 1
        row = BIMFederationVersion(
            federation_id=federation_id,
            version_number=number,
            label=label,
            note=note,
            created_by=str(user_id) if user_id else None,
            composition=build_composition(federation, members, models),
        )
        self.session.add(row)
        federation.version_number = number
        await self.session.flush()
        return row

    @staticmethod
    def _summary(row: BIMFederationVersion) -> FederationVersionSummary:
        return FederationVersionSummary(
            id=row.id,
            federation_id=row.federation_id,
            version_number=row.version_number,
            label=row.label,
            note=row.note,
            created_by=row.created_by,
            created_at=row.created_at,
            member_count=len((row.composition or {}).get("members", [])),
        )

    async def list_versions(self, federation_id: uuid.UUID) -> list[FederationVersionSummary]:
        await self._federation(federation_id)
        rows = await self.session.execute(
            select(BIMFederationVersion)
            .where(BIMFederationVersion.federation_id == federation_id)
            .order_by(BIMFederationVersion.version_number.desc())
        )
        return [self._summary(r) for r in rows.scalars().all()]

    async def get_version(self, federation_id: uuid.UUID, number: int) -> FederationVersionDetail:
        await self._federation(federation_id)
        row = (
            await self.session.execute(
                select(BIMFederationVersion).where(
                    BIMFederationVersion.federation_id == federation_id,
                    BIMFederationVersion.version_number == number,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Federation version not found")
        return FederationVersionDetail(**self._summary(row).model_dump(), composition=row.composition or {})

    async def restore_version(self, federation_id: uuid.UUID, number: int, user_id: str | None) -> BIMFederation:
        """Make a saved composition the live one and record that as a new version."""
        detail = await self.get_version(federation_id, number)
        federation = await self._federation(federation_id)
        comp = detail.composition
        existing = {m.bim_model_id: m for m in await self._members(federation_id)}
        wanted: dict[uuid.UUID, dict[str, Any]] = {}
        for entry in comp.get("members", []):
            try:
                wanted[uuid.UUID(entry["bim_model_id"])] = entry
            except (KeyError, ValueError, TypeError):
                continue
        live_models = await self._models(list(wanted))
        for model_id, member in existing.items():
            if model_id not in wanted:
                await self.session.delete(member)
        for model_id, entry in wanted.items():
            if model_id not in live_models:
                # The model row is gone; a restore cannot bring it back.
                continue
            member = existing.get(model_id)
            if member is None:
                member = BIMFederationModel(federation_id=federation_id, bim_model_id=model_id)
                self.session.add(member)
            member.discipline = entry.get("discipline") or "other"
            member.color_hint = entry.get("color_hint")
            member.visible = bool(entry.get("visible", True))
            member.opacity = float(entry.get("opacity", 1.0) or 1.0)
            member.z_order = int(entry.get("z_order", 0) or 0)
            member.pin_mode = entry.get("pin_mode") or "pinned"
            member.cde_container_id = _uuid_or_none(entry.get("cde_container_id"))
            member.cde_revision_id = _uuid_or_none(entry.get("cde_revision_id"))
            member.cde_revision_code = entry.get("cde_revision_code")
            member.update_notice = None
        if comp.get("origin_offset") is not None:
            federation.origin_offset = comp["origin_offset"]
        await self.session.flush()
        await self.session.refresh(federation)
        await self.save_version(federation_id, f"Restored v{number}", None, user_id)
        await self.session.refresh(federation)
        return federation

    # -- updates ----------------------------------------------------------

    async def compute_updates(self, federation_id: uuid.UUID) -> FederationUpdatesResponse:
        """Members with a newer ready model version or a newer published CDE revision."""
        federation = await self._federation(federation_id)
        members = await self._members(federation_id)
        project_models = await self._project_models(federation.project_id)
        by_id = {m.id: m for m in project_models}
        updates: list[FederationMemberUpdate] = []
        for member in members:
            current = by_id.get(member.bim_model_id)
            tip = chain_tip(member.bim_model_id, project_models)
            notice = member.update_notice or None
            revision_id = _uuid_or_none(notice.get("revision_id")) if notice else None
            target = tip
            source = "model_chain"
            if notice is not None:
                source = "cde_revision"
                rev_model = await self._model_for_revision_id(revision_id) if revision_id else None
                if rev_model is not None and is_ready(rev_model) and rev_model.id != member.bim_model_id:
                    target = rev_model
            if target is None and notice is None:
                continue
            updates.append(
                FederationMemberUpdate(
                    member_id=member.id,
                    current_model_id=member.bim_model_id,
                    current_model_name=current.name if current else "",
                    current_version=current.version if current else None,
                    target_model_id=target.id if target else None,
                    target_version=target.version if target else None,
                    cde_container_id=member.cde_container_id,
                    cde_revision_id=revision_id,
                    cde_revision_code=(notice or {}).get("revision_code"),
                    source=source,  # type: ignore[arg-type]
                    pin_mode=member.pin_mode or "pinned",
                    auto=(member.pin_mode == "latest" and target is not None),
                )
            )
        return FederationUpdatesResponse(federation_id=federation_id, updates=updates)

    async def _model_for_revision_id(self, revision_id: uuid.UUID) -> BIMModel | None:
        from app.modules.cde.models import DocumentRevision

        rev = await self.session.get(DocumentRevision, revision_id)
        return await model_for_revision(self.session, rev) if rev is not None else None

    async def switch_member(
        self,
        federation_id: uuid.UUID,
        model_id: uuid.UUID,
        target_model_id: uuid.UUID | None,
        user_id: str | None,
        *,
        record_version: bool = True,
    ) -> BIMFederationModel:
        """Point a member at a newer model. Issues keep their own recorded context."""
        federation = await self._federation(federation_id)
        member = await self._member(federation_id, model_id)
        if target_model_id is None:
            updates = await self.compute_updates(federation_id)
            hit = next((u for u in updates.updates if u.current_model_id == model_id and u.target_model_id), None)
            if hit is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "No newer version available for this member")
            target_model_id = hit.target_model_id
        assert target_model_id is not None
        target = await self.session.get(BIMModel, target_model_id)
        if target is None or target.project_id != federation.project_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Target model not found in this project")
        if not is_ready(target):
            raise HTTPException(status.HTTP_409_CONFLICT, "Target model is not ready yet")
        if target_model_id == member.bim_model_id:
            return member
        if await self._find_member(federation_id, target_model_id) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Target model is already a member of this federation")
        old_name = (await self.session.get(BIMModel, member.bim_model_id) or target).name
        member.bim_model_id = target_model_id
        link = await cde_link_for_model(self.session, target)
        if link and (member.cde_container_id in (None, link["container_id"])):
            member.cde_container_id = link["container_id"]
            member.cde_revision_id = link["revision_id"]
            member.cde_revision_code = link["revision_code"]
        member.update_notice = None
        await self.session.flush()
        if record_version:
            await self.save_version(federation_id, f"{old_name} to v{target.version}", None, user_id)
        return member

    async def _find_member(self, federation_id: uuid.UUID, model_id: uuid.UUID) -> BIMFederationModel | None:
        return (
            await self.session.execute(
                select(BIMFederationModel).where(
                    BIMFederationModel.federation_id == federation_id,
                    BIMFederationModel.bim_model_id == model_id,
                )
            )
        ).scalar_one_or_none()

    async def note_cde_revision(
        self, container_id: uuid.UUID, revision_id: uuid.UUID, revision_code: str
    ) -> list[tuple[BIMFederation, BIMFederationModel, bool]]:
        """Record a published revision on every member filed under the container.

        Returns ``(federation, member, switched)`` for each touched member. A
        ``latest`` member is switched at once when a ready model exists for the
        revision; every other member keeps its pin and shows the notice.
        """
        from app.modules.cde.models import DocumentRevision

        rows = (
            (
                await self.session.execute(
                    select(BIMFederationModel).where(BIMFederationModel.cde_container_id == container_id)
                )
            )
            .scalars()
            .all()
        )
        revision = await self.session.get(DocumentRevision, revision_id)
        new_model = await model_for_revision(self.session, revision) if revision is not None else None
        touched: list[tuple[BIMFederation, BIMFederationModel, bool]] = []
        for member in rows:
            if member.cde_revision_id == revision_id:
                continue
            federation = await self._federation(member.federation_id)
            member.update_notice = {
                "revision_id": str(revision_id),
                "revision_code": revision_code,
                "detected_at": datetime.now(UTC).isoformat(),
            }
            switched = False
            if member.pin_mode == "latest" and new_model is not None and is_ready(new_model):
                try:
                    await self.switch_member(
                        federation.id, member.bim_model_id, new_model.id, None, record_version=True
                    )
                    switched = True
                except HTTPException:
                    logger.info("latest-pin switch skipped for member %s", member.id)
            touched.append((federation, member, switched))
        await self.session.flush()
        return touched

    # -- context / alignment ---------------------------------------------

    async def get_context(self, federation_id: uuid.UUID) -> FederationContext:
        federation = await self._federation(federation_id)
        members = await self._members(federation_id)
        models = await self._models([m.bim_model_id for m in members])
        return build_context(federation, members, models)

    async def alignment(self, federation_id: uuid.UUID) -> FederationAlignmentResponse:
        federation = await self._federation(federation_id)
        members = await self._members(federation_id)
        models = await self._models([m.bim_model_id for m in members])
        rows = [
            (
                m.bim_model_id,
                models[m.bim_model_id].name if m.bim_model_id in models else "",
                m.discipline,
                models[m.bim_model_id].bounding_box if m.bim_model_id in models else None,
            )
            for m in sorted(members, key=lambda x: (x.z_order, str(x.id)))
        ]
        return compute_alignment(federation_id, federation.origin_offset or {}, rows)

    async def validate(self, federation_id: uuid.UUID, stale_pin_days: int = 14) -> Any:
        """Run the federation rule set over the live composition."""
        from app.core.validation.engine import ValidationEngine, rule_registry
        from app.modules.bim_hub.federation_validators import (
            FEDERATION_RULE_SET,
            register_federation_rules,
        )

        register_federation_rules()
        federation = await self._federation(federation_id)
        members = await self._members(federation_id)
        models = await self._models([m.bim_model_id for m in members])
        align = await self.alignment(federation_id)
        by_model = {a.bim_model_id: a for a in align.members}
        data = {
            "federation": {"id": str(federation.id), "name": federation.name},
            "members": [
                {
                    "bim_model_id": str(m.bim_model_id),
                    "model_name": models[m.bim_model_id].name if m.bim_model_id in models else "",
                    "pin_mode": m.pin_mode,
                    "update_notice": m.update_notice,
                    "alignment_flags": list(by_model[m.bim_model_id].flags) if m.bim_model_id in by_model else [],
                    "offset_from_set_m": by_model[m.bim_model_id].offset_from_set_m
                    if m.bim_model_id in by_model
                    else None,
                }
                for m in members
            ],
        }
        return await ValidationEngine(rule_registry).validate(
            data,
            [FEDERATION_RULE_SET],
            target_type="federation",
            target_id=str(federation_id),
            project_id=str(federation.project_id),
            metadata={"stale_pin_days": stale_pin_days},
        )

    # -- clash ------------------------------------------------------------

    async def run_clash(self, federation_id: uuid.UUID, payload: FederationClashRunCreate, user_id: str) -> Any:
        """Run the clash module over the visible, ready members and tag the run."""
        from app.modules.clash.schemas import ClashRunCreate
        from app.modules.clash.service import ClashService

        federation = await self._federation(federation_id)
        members = await self._members(federation_id)
        models = await self._models([m.bim_model_id for m in members])
        chosen = [m for m in members if m.visible and is_ready(models.get(m.bim_model_id))]
        if len(chosen) < 2:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "A federation clash run needs at least two visible, ready models",
            )
        context = build_context(federation, members, models)
        name = payload.name or f"{federation.name} v{federation.version_number or 0}"
        description = (
            "Federation "
            + str(federation.id)
            + " v"
            + str(federation.version_number or 0)
            + ": "
            + ", ".join(f"{m.model_name} v{m.model_version}" for m in context.models)
        )
        run = await ClashService(self.session).create_run(
            federation.project_id,
            ClashRunCreate(
                name=name,
                description=description[:2000],
                model_ids=[m.bim_model_id for m in chosen],
                clash_type=payload.clash_type,
                tolerance_m=payload.tolerance_m,
                clearance_m=payload.clearance_m,
                ignore_same_model=payload.ignore_same_model,
                mode="cross_discipline",
            ),
            user_id,
        )
        run.federation_id = federation.id
        await self.session.flush()
        return run

    async def list_clash_runs(self, federation_id: uuid.UUID) -> list[Any]:
        from app.modules.clash.models import ClashRun

        await self._federation(federation_id)
        rows = await self.session.execute(
            select(ClashRun).where(ClashRun.federation_id == federation_id).order_by(ClashRun.created_at.desc())
        )
        return list(rows.scalars().all())


def _uuid_or_none(value: Any) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None
