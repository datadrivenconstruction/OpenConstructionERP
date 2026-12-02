# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Draft a site notice from site photos: suggest, then a person confirms.

``suggest`` reads the picked photos (gallery photos or the panoramas of site-walk
points), works out what they show and proposes a defect description, remark
lines, the location and norm clauses, each with a confidence. Proposals are
stored as pending :class:`PhotoAISuggestion` rows of kind ``notice_draft``,
grouped by a batch id, so nothing reaches a notice until it is reviewed.

With a vision provider configured the model names the defect categories and
writes the description; without one (or when it fails) the categories come
from the photos' tags, category and caption matched against the preset's
keyword table. Remark wording always comes from the country preset and norm
clauses always come from the norms registry full-text search: the model never
writes a citation.

``confirm`` applies the reviewed items: it creates the draft notice through
:class:`SiteNoticeService`, links the photos with file references, records the
cited clauses in the norms registry and publishes
``site_notices.draft.created_from_photo``.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import publish_after_commit
from app.core.site_notice_presets import get_preset, photo_categories, photo_remark, preset_for_country
from app.modules.documents.models import ProjectPhoto
from app.modules.photos.models import PhotoAISuggestion, PhotoSiteWalk, PhotoSiteWalkPoint
from app.modules.site_notices import norms
from app.modules.site_notices.schemas import NoticeCreate, PhotoDraftConfirm, PhotoDraftRequest, RemarkIn

logger = logging.getLogger(__name__)

SUGGESTION_KIND = "notice_draft"
EVENT = "site_notices.draft.created_from_photo"
MAX_PHOTOS = 24
AI_MAX_PHOTOS = 3
FIELDS: tuple[str, ...] = ("description", "remark", "location", "norm")
_NORMS_PER_CATEGORY = 2

#: Rule-based confidence by where the category word was found.
_CONF_TAG = 0.7
_CONF_TEXT = 0.55
_CONF_NONE = 0.3


# ── Pure logic ────────────────────────────────────────────────────────────


def _words(text: str) -> str:
    return " " + re.sub(r"\s+", " ", (text or "").lower()) + " "


def classify(tags: list[str], texts: list[str], table: dict[str, list[str]] | None = None) -> list[tuple[str, float]]:
    """Defect categories with a rule confidence, best first; ``general`` when nothing matches.

    A keyword in a tag counts more than one in a caption or note. Keywords are
    stems, so ``трещин`` matches ``трещины``.
    """
    table = photo_categories() if table is None else table
    tag_text = _words(" | ".join(tags))
    free_text = _words(" | ".join(texts))
    found: dict[str, float] = {}
    for category, keywords in table.items():
        for word in keywords:
            if not word:
                continue
            if word in tag_text:
                found[category] = max(found.get(category, 0.0), _CONF_TAG)
            elif word in free_text:
                found[category] = max(found.get(category, 0.0), _CONF_TEXT)
    if not found:
        return [("general", _CONF_NONE)]
    return sorted(found.items(), key=lambda kv: (-kv[1], kv[0]))


def norm_query(terms: list[str]) -> str:
    """One OR query for the registry's web-search syntax, so any term can match."""
    clean = [t.strip().replace('"', "") for t in terms if t and t.strip()]
    return " or ".join(f'"{t}"' if " " in t else t for t in dict.fromkeys(clean))


def norm_confidence(rank: float, best: float, base: float) -> float:
    """Clause confidence: the category's confidence scaled by the clause's rank against the best hit."""
    share = rank / best if best > 0 else 0.0
    return round(max(0.1, min(0.95, base * (0.6 + 0.4 * share))), 2)


def parse_ai(parsed: Any, allowed: set[str]) -> dict[str, Any]:
    """Keep only what the model may decide: a description and categories from the fixed list."""
    from app.modules.photos.logic import clamp_confidence

    out: dict[str, Any] = {"description": None, "categories": []}
    if not isinstance(parsed, dict):
        return out
    d = parsed.get("defect")
    if isinstance(d, dict) and isinstance(d.get("text"), str) and d["text"].strip():
        conf = clamp_confidence(d.get("confidence"))
        if conf is not None:
            out["description"] = (d["text"].strip()[:2000], conf)
    for row in parsed.get("categories") or []:
        if not isinstance(row, dict):
            continue
        cat, conf = str(row.get("category") or ""), clamp_confidence(row.get("confidence"))
        if cat in allowed and conf is not None:
            out["categories"].append((cat, conf))
    return out


def ai_prompt(categories: list[str], language: str) -> str:
    return (
        "This is a construction site photo taken by a site engineer to record a defect or an unsafe condition. "
        f'Reply with JSON only: {{"defect": {{"text": "<one or two factual sentences in language \'{language}\' '
        'describing what is wrong>", "confidence": <0..1>}, "categories": [{"category": "<one of: '
        f'{", ".join(categories)}>", "confidence": <0..1>}}]}}. '
        "Use only the listed categories. Do not cite any standard or regulation."
    )


# ── Service ───────────────────────────────────────────────────────────────


class PhotoDraftService:
    """Suggest and confirm a draft notice from photos. Callers verify project access first."""

    def __init__(self, session: AsyncSession, caller: Any | None = None) -> None:
        self.session = session
        self.caller = caller

    # -- inputs --

    async def _photos(self, project_id: uuid.UUID, ids: list[uuid.UUID]) -> list[ProjectPhoto]:
        if not ids:
            return []
        rows = (await self.session.execute(select(ProjectPhoto).where(ProjectPhoto.id.in_(ids)))).scalars().all()
        by_id = {p.id: p for p in rows}
        missing = [i for i in ids if i not in by_id or by_id[i].project_id != project_id]
        if missing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Photo not found on this project")
        return [by_id[i] for i in dict.fromkeys(ids)]

    async def _points(
        self, project_id: uuid.UUID, ids: list[uuid.UUID]
    ) -> list[tuple[PhotoSiteWalkPoint, PhotoSiteWalk]]:
        if not ids:
            return []
        stmt = (
            select(PhotoSiteWalkPoint, PhotoSiteWalk)
            .join(PhotoSiteWalk, PhotoSiteWalk.id == PhotoSiteWalkPoint.walk_id)
            .where(PhotoSiteWalkPoint.id.in_(ids), PhotoSiteWalkPoint.project_id == project_id)
        )
        rows = list((await self.session.execute(stmt)).all())
        if len(rows) != len(set(ids)):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Site walk point not found")
        return [(p, w) for p, w in rows]

    async def _project(self, project_id: uuid.UUID) -> Any:
        from app.modules.projects.models import Project

        project = await self.session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
        return project

    async def _prior_ai(self, photo_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
        """Tags, captions and hazards the photo module's own AI already proposed (not rejected)."""
        stmt = select(PhotoAISuggestion).where(
            PhotoAISuggestion.photo_id.in_(photo_ids),
            PhotoAISuggestion.kind.in_(("caption", "tags", "hazard")),
            PhotoAISuggestion.status != "rejected",
        )
        out: dict[uuid.UUID, list[str]] = {}
        for s in (await self.session.execute(stmt)).scalars():
            p = s.payload or {}
            words = [*(p.get("tags") or []), p.get("text") or "", p.get("hazard") or ""]
            out.setdefault(s.photo_id, []).extend(str(w) for w in words if w)
        return out

    async def _location(self, project_id: uuid.UUID, photos: list[ProjectPhoto], points: list[Any]) -> Any:
        """``(label, location_id, confidence)`` from the photo's location, its zone, or the walk point."""
        from app.modules.locations.service import resolve_location

        candidates: list[tuple[dict[str, Any], float, str]] = []
        for p in photos:
            if p.location_id:
                candidates.append(({"location_id": p.location_id}, 0.95, ""))
            if p.zone:
                candidates.append(({"text": p.zone}, 0.8, p.zone))
        for point, walk in points:
            for text in (point.zone, walk.zone):
                if text:
                    candidates.append(({"text": text}, 0.8, text))
            for storey in (point.bim_storey, walk.bim_storey):
                if storey:
                    candidates.append(({"storey": storey}, 0.7, storey))
            if walk.plan_level:
                candidates.append(({"text": walk.plan_level}, 0.6, walk.plan_level))
        for kwargs, conf, raw in candidates:
            try:
                loc = await resolve_location(self.session, project_id, **kwargs)
            except Exception:  # noqa: BLE001 - the locations module is optional
                loc = None
            if loc is not None:
                label = f"{loc.code} {loc.name}".strip() if loc.code and loc.code != loc.name else loc.name
                return label[:500], str(loc.id), conf
        for _kwargs, conf, raw in candidates:
            if raw:
                return raw[:500], None, round(conf * 0.6, 2)
        return None

    # -- AI --

    async def _ai(self, photos: list[ProjectPhoto], user_id: str, language: str) -> tuple[dict[str, Any], Any, Any]:
        """Model reading of up to ``AI_MAX_PHOTOS`` photos, one at a time; empty when no provider or it fails."""
        from app.modules.ai.ai_client import extract_json
        from app.modules.photos.service import (
            _default_ai_caller,
            downscale_for_ai,
            resolve_photo_file,
            resolve_preview_file,
        )

        caller = self.caller or _default_ai_caller
        allowed = sorted(photo_categories())
        merged: dict[str, Any] = {"description": None, "categories": []}
        provider = model = None
        for photo in photos[:AI_MAX_PHOTOS]:
            path = (resolve_preview_file(photo) if photo.is_panorama else None) or resolve_photo_file(photo)
            if path is None or not path.is_file():
                continue
            try:
                small = await asyncio.to_thread(lambda p=path: downscale_for_ai(p.read_bytes()))
                raw, provider, model = await caller(
                    self.session, user_id, ai_prompt(allowed, language), base64.b64encode(small).decode("ascii")
                )
                del small
                got = parse_ai(extract_json(raw), set(allowed))
            except ValueError:
                return merged, None, None  # no provider configured: the rule flow takes over
            except Exception:  # noqa: BLE001 - a provider failure degrades to the rule flow
                logger.warning("site_notices: photo AI failed", exc_info=True)
                continue
            if got["description"] and (
                merged["description"] is None or got["description"][1] > merged["description"][1]
            ):
                merged["description"] = got["description"]
            merged["categories"].extend(got["categories"])
        return merged, provider, model

    # -- norms --

    async def _norms(self, project_id: uuid.UUID, terms: list[str], country: str | None) -> list[dict[str, Any]]:
        """Clauses for *terms*: the project's applicable norms first, else the preset country's current norms."""
        query = norm_query(terms)
        if not query:
            return []
        try:
            from app.modules.norms_registry.api import search_norms

            async with self.session.begin_nested():
                hits = await search_norms(self.session, project_id, query, k=_NORMS_PER_CATEGORY)
            if not hits:
                from app.modules.norms_registry.service import NormsRegistryService

                async with self.session.begin_nested():
                    found = await NormsRegistryService(self.session).search(
                        query, country=country, current_only=True, k=_NORMS_PER_CATEGORY
                    )
                hits = [h.model_dump(mode="json") for h in found.items]
            return [
                {
                    "clause_id": str(h["clause_id"]),
                    "citation": h.get("citation") or "",
                    "title": h.get("title") or "",
                    "document_code": h.get("document_code") or "",
                    "deep_link": h.get("deep_link") or "",
                    "rank": float(h.get("rank") or 0.0),
                }
                for h in hits
            ]
        except Exception:  # noqa: BLE001 - without a registry a remark keeps free text
            logger.info("site_notices: norms registry search unavailable", exc_info=True)
            found_free = await norms.search(self.session, " ".join(terms[:1]), country=country, limit=2)
            return [
                {"clause_id": c.clause_id, "citation": c.reference, "title": c.title, "rank": 1.0, "deep_link": ""}
                for c in found_free
            ]

    # -- suggest --

    async def suggest(self, data: PhotoDraftRequest, user_id: str) -> dict[str, Any]:
        project = await self._project(data.project_id)
        points = await self._points(data.project_id, list(data.walk_point_ids))
        photo_ids = list(dict.fromkeys([*data.photo_ids, *(p.photo_id for p, _w in points if p.photo_id)]))
        if not photo_ids:
            raise HTTPException(status_code=422, detail="Pick at least one photo or a site-walk point with a photo")
        if len(photo_ids) > MAX_PHOTOS:
            raise HTTPException(status_code=422, detail=f"At most {MAX_PHOTOS} photos per notice")
        photos = await self._photos(data.project_id, photo_ids)
        code = get_preset(data.preset or preset_for_country(getattr(project, "country_code", None)))["code"]
        preset = get_preset(code)
        language = str(preset.get("language") or "en")

        prior = await self._prior_ai(photo_ids)
        tags = [str(t) for p in photos for t in (p.tags or [])] + [p.category for p in photos if p.category]
        texts = [p.caption or "" for p in photos] + [w for p in photos for w in prior.get(p.id, [])]
        texts += [pt.note or "" for pt, _w in points]
        rule_cats = classify(tags, texts)

        ai: dict[str, Any] = {"description": None, "categories": []}
        provider = model = None
        if data.use_ai:
            ai, provider, model = await self._ai(photos, user_id, language)
        source = "ai" if ai["categories"] or ai["description"] else "rules"
        categories: dict[str, float] = {}
        for cat, conf in ai["categories"] or rule_cats:
            categories[cat] = max(categories.get(cat, 0.0), conf)
        ordered = sorted(categories.items(), key=lambda kv: -kv[1])[:5]

        batch = uuid.uuid4().hex
        anchor = photos[0].id
        items: list[dict[str, Any]] = []

        def add(field: str, value: dict[str, Any], conf: float, origin: str) -> None:
            items.append({"field": field, "value": value, "confidence": round(conf, 2), "source": origin})

        if ai["description"]:
            add("description", {"text": ai["description"][0]}, ai["description"][1], "ai")
        else:
            caption = next((p.caption for p in photos if p.caption), "")
            first = photo_remark(code, ordered[0][0])
            add(
                "description",
                {"text": caption or first.get("description", "")},
                0.5 if caption else ordered[0][1],
                "rules",
            )

        location = await self._location(data.project_id, photos, points)
        if location is not None:
            add("location", {"text": location[0], "location_id": location[1]}, location[2], "metadata")

        country = preset.get("country")
        for cat, conf in ordered:
            tpl = photo_remark(code, cat)
            add(
                "remark",
                {
                    "category": cat,
                    "description": tpl.get("description", ""),
                    "required_action": tpl.get("required_action", ""),
                    "location": location[0] if location else "",
                },
                conf,
                source if ai["categories"] else "rules",
            )
            terms = [*(tpl.get("norm_terms") or []), *([t for t in tags if t] if cat == "general" else [])]
            hits = await self._norms(data.project_id, terms, country)
            best = max((h["rank"] for h in hits), default=0.0)
            for h in hits:
                if any(i["field"] == "norm" and i["value"]["clause_id"] == h["clause_id"] for i in items):
                    continue
                add(
                    "norm",
                    {k: h.get(k, "") for k in ("clause_id", "citation", "title", "document_code", "deep_link")}
                    | {"category": cat},
                    norm_confidence(h["rank"], best, conf),
                    "registry",
                )

        common = {
            "batch": batch,
            "project_id": str(data.project_id),
            "photo_ids": [str(i) for i in photo_ids],
            "walk_point_ids": [str(p.id) for p, _w in points],
            "preset": code,
            "kind": data.kind,
        }
        rows = []
        for item in items:
            row = PhotoAISuggestion(
                photo_id=anchor,
                kind=SUGGESTION_KIND,
                payload={**common, **item},
                confidence=item["confidence"],
                provider=provider if item["source"] == "ai" else None,
                model=model if item["source"] == "ai" else None,
                status="pending",
            )
            self.session.add(row)
            rows.append(row)
        await self.session.flush()
        return {
            "batch": batch,
            "project_id": str(data.project_id),
            "preset": code,
            "kind": data.kind,
            "source": source,
            "provider": provider,
            "photo_ids": common["photo_ids"],
            "walk_point_ids": common["walk_point_ids"],
            "items": [suggestion_out(r) for r in rows],
        }

    # -- confirm --

    async def _batch(self, project_id: uuid.UUID, batch: str, any_id: str) -> list[PhotoAISuggestion]:
        """Every pending suggestion of *batch*; the batch is found through one of its suggestion ids."""
        try:
            first = await self.session.get(PhotoAISuggestion, uuid.UUID(any_id))
        except ValueError:
            first = None
        if first is None or first.kind != SUGGESTION_KIND or (first.payload or {}).get("batch") != batch:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Suggestion batch not found")
        stmt = select(PhotoAISuggestion).where(
            PhotoAISuggestion.photo_id == first.photo_id, PhotoAISuggestion.kind == SUGGESTION_KIND
        )
        rows = [
            s
            for s in (await self.session.execute(stmt)).scalars()
            if (s.payload or {}).get("batch") == batch and (s.payload or {}).get("project_id") == str(project_id)
        ]
        if not rows:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Suggestion batch not found")
        if any(s.status != "pending" for s in rows):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="These suggestions were already reviewed")
        return rows

    async def confirm(self, data: PhotoDraftConfirm, user_id: str) -> Any:
        from app.modules.site_notices.service import TARGET_TYPE, SiteNoticeService

        rows = await self._batch(data.project_id, data.batch, str(data.decisions[0].suggestion_id))
        common = rows[0].payload or {}
        photo_ids = [uuid.UUID(str(i)) for i in common.get("photo_ids") or []]
        photos = await self._photos(data.project_id, photo_ids)
        by_id = {str(s.id): s for s in rows}
        decisions = {str(d.suggestion_id): d for d in data.decisions}
        if set(decisions) - set(by_id):
            raise HTTPException(status_code=422, detail="A decision names a suggestion outside this batch")

        accepted: dict[str, list[dict[str, Any]]] = {f: [] for f in FIELDS}
        now = datetime.now(UTC)
        for sid, s in by_id.items():
            d = decisions.get(sid)
            action = d.action if d is not None else "reject"
            s.reviewed_by, s.reviewed_at = user_id, now
            if action == "reject":
                s.status = "rejected"
                continue
            payload = dict(s.payload or {})
            value = dict(payload.get("value") or {})
            if action == "edit" and d is not None and d.value:
                if payload.get("field") == "norm":
                    value["clause_id"] = str(d.value.get("clause_id") or value.get("clause_id") or "")
                else:
                    value.update({k: v for k, v in d.value.items() if isinstance(v, str)})
                payload["value"] = value
                s.payload = payload
            s.status = "accepted"
            accepted[str(payload.get("field"))].append(value)

        description = next((v.get("text", "") for v in accepted["description"] if v.get("text")), "")
        location = next((v.get("text", "") for v in accepted["location"] if v.get("text")), "")
        clause_ids = [v["clause_id"] for v in accepted["norm"] if v.get("clause_id")]
        by_cat: dict[Any, Any] = {}
        for v in accepted["norm"]:
            by_cat.setdefault(v.get("category"), v.get("clause_id"))
        remarks: list[RemarkIn] = []
        for n, v in enumerate(accepted["remark"]):
            text = (v.get("description") or "").strip()
            if n == 0 and description and text not in description:
                text = f"{description}\n{text}".strip()
            remarks.append(
                RemarkIn(
                    description=text or description,
                    location=(v.get("location") or location)[:500] or None,
                    required_action=v.get("required_action") or None,
                    norm_clause_id=by_cat.get(v.get("category")) or (clause_ids[0] if clause_ids else None),
                )
            )
        if not remarks and description:
            remarks.append(
                RemarkIn(
                    description=description,
                    location=location or None,
                    norm_clause_id=clause_ids[0] if clause_ids else None,
                )
            )
        if not remarks:
            raise HTTPException(status_code=422, detail="Accept a description or at least one remark")

        subject = (data.subject or description.split("\n")[0] or remarks[0].description or "")[:500].strip()
        svc = SiteNoticeService(self.session)
        notice = await svc.create(
            NoticeCreate(
                project_id=data.project_id,
                kind=data.kind or common.get("kind") or "site_instruction",
                preset=data.preset or common.get("preset"),
                subject=subject or "-",
                recipient_name=data.recipient_name or "",
                remarks=remarks,
            ),
            user_id,
        )
        point_ids = [str(i) for i in common.get("walk_point_ids") or []]
        notice.metadata_ = {
            **(notice.metadata_ or {}),
            "from_photos": {
                "batch": data.batch,
                "photo_ids": [str(i) for i in photo_ids],
                "walk_point_ids": point_ids,
                "suggestions_accepted": sum(1 for s in rows if s.status == "accepted"),
                "suggestions_rejected": sum(1 for s in rows if s.status == "rejected"),
            },
        }
        for photo in photos:
            await self._link_photo(notice, photo, user_id, TARGET_TYPE)
        await self._link_clauses(notice, clause_ids, user_id)
        await self._mark_points(point_ids, notice, user_id)
        await self.session.flush()
        publish_after_commit(
            self.session,
            EVENT,
            {
                "notice_id": str(notice.id),
                "project_id": str(notice.project_id),
                "kind": notice.kind,
                "preset": notice.preset,
                "photo_ids": [str(i) for i in photo_ids],
                "walk_point_ids": point_ids,
                "clause_ids": clause_ids,
                "remark_count": len(notice.remarks or []),
                "created_by": user_id,
            },
            source_module="site_notices",
        )
        return notice

    async def _link_photo(self, notice: Any, photo: ProjectPhoto, user_id: str, target_type: str) -> None:
        from app.modules.file_references.schemas import FileReferenceCreate
        from app.modules.file_references.service import create_reference

        async with self.session.begin_nested():
            await create_reference(
                self.session,
                FileReferenceCreate(
                    project_id=notice.project_id,
                    file_kind="photo",
                    file_id=str(photo.id),
                    target_type=target_type,
                    target_id=str(notice.id),
                    relation="source_photo",
                    target_label=(notice.subject or "")[:255] or None,
                ),
                uuid.UUID(user_id) if user_id else None,
            )

    async def _link_clauses(self, notice: Any, clause_ids: list[str], user_id: str) -> None:
        for cid in dict.fromkeys(clause_ids):
            try:
                from app.modules.norms_registry.api import link_clause

                async with self.session.begin_nested():
                    await link_clause(
                        self.session,
                        uuid.UUID(cid),
                        "instruction",
                        notice.id,
                        project_id=notice.project_id,
                        user_id=user_id,
                    )
            except Exception:  # noqa: BLE001 - the remark keeps its printed reference
                logger.warning("site_notices: clause link not recorded", exc_info=True)

    async def _mark_points(self, point_ids: list[str], notice: Any, user_id: str) -> None:
        """Show the notice on the site-walk points it was raised from, like a punch item or NCR."""
        for pid in point_ids:
            point = await self.session.get(PhotoSiteWalkPoint, uuid.UUID(pid))
            if point is None:
                continue
            entry = {
                "kind": "site_notice",
                "id": str(notice.id),
                "created_by": user_id,
                "created_at": datetime.now(UTC).isoformat(),
            }
            point.issues = [*list(point.issues or []), entry]


def suggestion_out(s: PhotoAISuggestion) -> dict[str, Any]:
    p = s.payload or {}
    return {
        "id": str(s.id),
        "field": p.get("field"),
        "value": p.get("value") or {},
        "confidence": float(s.confidence or 0.0),
        "source": p.get("source"),
        "status": s.status,
    }


__all__ = ["EVENT", "SUGGESTION_KIND", "PhotoDraftService", "classify", "norm_confidence", "norm_query", "parse_ai"]
