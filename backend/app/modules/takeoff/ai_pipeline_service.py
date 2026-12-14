# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Run record, profile store and review actions for the AI takeoff pipeline (R12, R13, R15, R16).

The pure stages live in :mod:`app.modules.takeoff.ai_pipeline`; this service owns the database
side: it resolves the profile and the provider, runs the pipeline for one page, stores every
candidate as a ``proposed`` measurement stamped with the run, and implements bulk accept,
reject, edit and undo-whole-run. Nothing reaches a bill of quantities before a human accepts it.
"""

from __future__ import annotations

import base64
import logging
import time
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.takeoff import ai_pipeline as pipe
from app.modules.takeoff import ai_profiles as profiles_mod
from app.modules.takeoff.ai_profiles import RecognitionProfile
from app.modules.takeoff.models import AiTakeoffRun, TakeoffMeasurement, TakeoffRecognitionProfile
from app.modules.takeoff.repository import AiTakeoffRunRepository, MeasurementRepository, TakeoffRepository

logger = logging.getLogger(__name__)

SOURCE = "ai_takeoff"
RUN_MODE = "pipeline"
_MAX_TOKENS = 2048
_PREFLIGHT_TOKENS = 5000
_PACKS_ROOT = Path(__file__).resolve().parents[4] / "packs"
_COLORS = {"area": "#10B981", "count": "#F59E0B", "distance": "#3B82F6"}


class PipelineError(Exception):
    """A run could not start; ``code`` is a stable machine reason the router maps to HTTP."""

    def __init__(self, code: str, status_code: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


class AiPipelineService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        run_repo: Any | None = None,
        measurement_repo: Any | None = None,
        doc_repo: Any | None = None,
    ) -> None:
        self.session = session
        self.run_repo = run_repo or AiTakeoffRunRepository(session)
        self.measurement_repo = measurement_repo or MeasurementRepository(session)
        self.doc_repo = doc_repo or TakeoffRepository(session)

    # ── profiles (R13) ──────────────────────────────────────────────────────

    async def _db_rows(self) -> list[TakeoffRecognitionProfile]:
        res = await self.session.execute(select(TakeoffRecognitionProfile))
        return list(res.scalars().all())

    async def list_profiles(self, *, include_disabled: bool = False) -> list[dict[str, Any]]:
        """Built-ins, then pack profiles, then admin rows; a later layer overrides an earlier key."""
        merged: dict[str, tuple[RecognitionProfile, str]] = {
            k: (v, "builtin") for k, v in profiles_mod.BUILTIN_PROFILES.items()
        }
        for p in profiles_mod.discover_pack_profiles(_PACKS_ROOT):
            merged[p.key] = (p, "pack")
        for row in await self._db_rows():
            prof = profiles_mod.profile_from_dict(
                {**(row.data or {}), "key": row.key, "name": row.name, "trade": row.trade}
            )
            prof.enabled = bool(row.enabled)
            merged[row.key] = (prof, "custom")
        out = []
        for prof, origin in merged.values():
            if prof.enabled or include_disabled:
                out.append({**prof.to_dict(), "origin": origin})
        return sorted(out, key=lambda d: (d["origin"] != "builtin", d["key"]))

    async def get_profile(self, key: str) -> RecognitionProfile | None:
        for d in await self.list_profiles(include_disabled=True):
            if d["key"] == key:
                d = dict(d)
                d.pop("origin", None)
                return profiles_mod.profile_from_dict(d)
        return None

    async def save_profile(self, raw: dict[str, Any], *, user_id: str) -> tuple[RecognitionProfile | None, list[str]]:
        prof = profiles_mod.profile_from_dict(raw)
        errors = profiles_mod.validate_profile(prof)
        if errors:
            return None, errors
        rows = [r for r in await self._db_rows() if r.key == prof.key]
        body = prof.to_dict()
        for k in ("key", "name", "trade", "enabled"):
            body.pop(k, None)
        if rows:
            row = rows[0]
            row.name, row.trade, row.enabled, row.data, row.updated_by = (
                prof.name,
                prof.trade,
                prof.enabled,
                body,
                user_id,
            )
        else:
            self.session.add(
                TakeoffRecognitionProfile(
                    key=prof.key, name=prof.name, trade=prof.trade, enabled=prof.enabled, data=body, updated_by=user_id
                )
            )
        await self.session.flush()
        return prof, []

    async def delete_profile(self, key: str) -> bool:
        """Remove the admin row; a built-in or pack profile of that key reappears as it shipped."""
        rows = [r for r in await self._db_rows() if r.key == key]
        for r in rows:
            await self.session.delete(r)
        await self.session.flush()
        return bool(rows)

    async def export_profiles(self) -> dict[str, Any]:
        items = await self.list_profiles(include_disabled=True)
        profs = []
        for d in items:
            d = dict(d)
            d.pop("origin", None)
            profs.append(profiles_mod.profile_from_dict(d))
        return profiles_mod.export_profiles(profs)

    async def import_profiles(self, doc: Any, *, user_id: str) -> dict[str, Any]:
        ok, bad = profiles_mod.parse_import(doc)
        saved = []
        for prof in ok:
            await self.save_profile(prof.to_dict(), user_id=user_id)
            saved.append(prof.key)
        return {"imported": saved, "rejected": bad}

    # ── run (R12) ───────────────────────────────────────────────────────────

    async def start_run(
        self,
        *,
        project_id: uuid.UUID,
        document_id: str,
        page: int,
        profile_key: str,
        scale_pixels_per_unit: float | None,
        user_id: str,
    ) -> AiTakeoffRun:
        """Create the run record. The caller schedules :meth:`execute_run`."""
        prof = await self.get_profile(profile_key)
        if prof is None or not prof.enabled:
            raise PipelineError("profile_not_found", 404)
        doc = await self.doc_repo.get_by_id(uuid.UUID(document_id))
        if doc is None:
            raise PipelineError("document_not_found", 404)
        run = await self.run_repo.create(
            AiTakeoffRun(
                project_id=project_id,
                document_id=document_id,
                page=page,
                mode=RUN_MODE,
                user_id=uuid.UUID(user_id),
                created_by=user_id,
                status="queued",
                scale_pixels_per_unit=scale_pixels_per_unit,
                metadata_={"profile_key": prof.key, "pipeline": None, "quality": None},
            )
        )
        return run

    async def recognize_page(
        self,
        doc: Any,
        page: int,
        scale_pixels_per_unit: float | None,
        *,
        user_id: str,
        profile_key: str = "building",
        pdf_loader: Any | None = None,
    ) -> dict[str, Any]:
        """Offline reading of one page: the pipeline with no model step, run inline.

        Backs the legacy ``/recognize/`` URL. Returns the proposals in the old candidate shape
        plus the run id; ``failure`` carries the run's failure reason when it did not finish.
        """
        run = await self.start_run(
            project_id=doc.project_id,
            document_id=str(doc.id),
            page=page,
            profile_key=profile_key,
            scale_pixels_per_unit=scale_pixels_per_unit,
            user_id=user_id,
        )
        await self.execute_run(run.id, user_id=user_id, pdf_loader=pdf_loader)
        run = await self.run_repo.get_by_id(run.id)
        failure = run.failure_reason if run is not None and run.status == "failed" else None
        pipeline = str((run.metadata_ or {}).get("pipeline") or "none") if run is not None else "none"
        dimension = {"area": "area", "distance": "length", "count": "count"}
        candidates = []
        for row in await self.run_rows(run.id) if run is not None else []:
            m = row.metadata_ if isinstance(row.metadata_, dict) else {}
            candidates.append(
                {
                    "type": row.type,
                    "points": row.points,
                    "value": row.measurement_value,
                    "dimension": dimension.get(row.type, ""),
                    "count": row.count_value,
                    "confidence": row.confidence or 0.0,
                    "reason": str(m.get("reason") or ""),
                    "measurement_id": str(row.id),
                }
            )
        return {
            "candidates": candidates,
            "pipeline": pipeline,
            "failure": failure,
            "run_id": str(run.id) if run is not None else None,
        }

    async def _fail(self, run_id: uuid.UUID, reason: str, started: float, meta: dict[str, Any]) -> None:
        await self.run_repo.update_fields(
            run_id,
            status="failed",
            failure_reason=reason,
            duration_ms=int((time.monotonic() - started) * 1000),
            metadata_=meta,
        )

    async def execute_run(
        self,
        run_id: uuid.UUID,
        *,
        user_id: str,
        resolver: Any | None = None,
        label_call: Any | None = None,
        pdf_loader: Any | None = None,
    ) -> None:
        """Run the pipeline for one page and store the candidates as proposals.

        ``resolver`` returns the provider for the user (see :mod:`app.modules.ai.tenant_settings`),
        ``label_call`` replaces the model call and ``pdf_loader`` the PDF read; both seams exist so
        tests run with no network and no files.
        """
        from app.core.ai.pricing import estimate_cost_usd

        started = time.monotonic()
        run = await self.run_repo.get_by_id(run_id)
        if run is None:
            return
        meta: dict[str, Any] = dict(run.metadata_ or {})
        prof = await self.get_profile(str(meta.get("profile_key", "")))
        if prof is None:
            await self._fail(run_id, "profile_not_found", started, meta)
            return

        await self.run_repo.update_fields(run_id, status="rasterizing")
        try:
            page_data = (pdf_loader or self._load_page)(run.document_id, run.page)
        except FileNotFoundError:
            await self._fail(run_id, "pdf_not_on_disk", started, meta)
            return
        except Exception:
            logger.exception("ai takeoff run %s could not read the page", run_id)
            await self._fail(run_id, "page_unreadable", started, meta)
            return

        await self.run_repo.update_fields(run_id, status="reading")
        resolved = None
        provider_note: str | None = None
        if resolver is not None:
            try:
                resolved = await resolver(user_id)
            except Exception:  # noqa: BLE001 - no provider is a normal state, vector work still runs
                provider_note = "no_ai_provider"

        tokens_box = {"n": 0}
        label_fn = None
        image_b64 = None
        if label_call is not None or resolved is not None:
            cap = self._cost_cap(resolved)
            spent = await self.run_repo.rolling_spend_usd(uuid.UUID(user_id))
            est = float(estimate_cost_usd(getattr(resolved, "model", None), _PREFLIGHT_TOKENS))
            if cap is not None and spent + est > cap:
                provider_note = "cost_cap"
            else:
                label_fn = label_call or self._make_label_fn(resolved)
                image_b64 = page_data.get("png_b64")

        from app.modules.ai.ai_client import extract_json

        result = await pipe.run_pipeline(
            drawings=page_data["drawings"],
            words=page_data["words"],
            profile=prof,
            scale=run.scale_pixels_per_unit,
            raster_fn=page_data.get("raster_fn"),
            label_fn=label_fn,
            image_b64=image_b64,
            extract_json=extract_json,
        )
        tokens_box["n"] = result.tokens
        if provider_note:
            result.notes.append(provider_note)

        await self.run_repo.update_fields(run_id, status="validating")
        rows = self._build_rows(run, prof, result, page_data, user_id)
        if rows:
            await self.measurement_repo.create_bulk(rows)

        model = getattr(resolved, "model", None)
        cost = float(estimate_cost_usd(model, tokens_box["n"])) if tokens_box["n"] else 0.0
        meta.update(
            {
                "pipeline": result.pipeline,
                "quality": result.quality,
                "stages": result.stages,
                "legend": result.legend,
                "notes": result.notes,
                "unsure_count": sum(1 for c in result.candidates if c.get("unsure")),
                "provider_source": getattr(resolved, "source", None),
            }
        )
        await self.run_repo.update_fields(
            run_id,
            status="review",
            provider=getattr(resolved, "provider", None) if tokens_box["n"] else None,
            model_used=model if tokens_box["n"] else None,
            total_tokens=tokens_box["n"],
            cost_usd_estimate=cost,
            duration_ms=int((time.monotonic() - started) * 1000),
            proposal_count=len(rows),
            validation_report={"quality_class": result.quality.get("class"), "reasons": result.quality.get("reasons")},
            metadata_=meta,
        )

    @staticmethod
    def _cost_cap(resolved: Any) -> float | None:
        cap = getattr(resolved, "cost_cap_usd", None)
        if cap is not None:
            return float(cap)
        from app.modules.takeoff.service import _takeoff_ai_max_cost_usd

        return _takeoff_ai_max_cost_usd()

    @staticmethod
    def _make_label_fn(resolved: Any):
        from app.modules.ai.ai_client import call_ai

        async def _fn(prompt: str, image_b64: str | None) -> tuple[str, int]:
            return await call_ai(
                system="You label regions of a construction drawing. Reply with JSON only.",
                prompt=prompt,
                image_base64=image_b64,
                image_media_type="image/png",
                max_tokens=_MAX_TOKENS,
                **resolved.call_kwargs(),
            )

        return _fn

    @staticmethod
    def _load_page(document_id: str, page: int) -> dict[str, Any]:
        """Read the PDF page: vector drawings, words, a PNG for the model and a raster fallback."""
        from app.core import pdf_reader
        from app.modules.takeoff.service import _find_existing_takeoff_pdf

        path = _find_existing_takeoff_pdf(document_id)
        if path is None:
            raise FileNotFoundError(document_id)
        pdf = pdf_reader.open_pdf(path.read_bytes())
        try:
            pg = pdf[page - 1]
            drawings = pg.drawings()
            words = pg.words()
            w_pt, h_pt = float(pg.rect.width), float(pg.rect.height)
            data: dict[str, Any] = {"drawings": drawings, "words": words, "page_w": w_pt, "page_h": h_pt}
            if drawings:
                try:
                    data["png_b64"] = base64.b64encode(pg.render(dpi=100).png()).decode("ascii")
                except Exception:  # noqa: BLE001 - the picture only helps the model
                    data["png_b64"] = None
            else:
                pix = pg.render(dpi=150)
                samples, height, width, channels = pix.samples, pix.height, pix.width, pix.n

                def _raster() -> list[dict[str, Any]]:
                    import numpy as np

                    from app.modules.takeoff import raster_recognize

                    arr = np.frombuffer(samples, dtype=np.uint8).reshape(height, width, channels)
                    img = np.ascontiguousarray(arr[:, :, 2::-1]) if channels >= 3 else arr.reshape(height, width)
                    return raster_recognize.recognize_raster(img, w_pt, h_pt, None)

                data["raster_fn"] = _raster
            return data
        finally:
            pdf.close()

    def _build_rows(
        self,
        run: AiTakeoffRun,
        prof: RecognitionProfile,
        result: pipe.PipelineResult,
        page_data: dict[str, Any],
        user_id: str,
    ) -> list[TakeoffMeasurement]:
        rows: list[TakeoffMeasurement] = []
        for c in result.candidates:
            cls = prof.class_by_key(c.get("class_key"))
            kind = c["type"]
            value = c.get("value")
            verdict = "unsure" if c.get("unsure") else "ok"
            meta = {
                "ai_takeoff_run_id": str(run.id),
                "profile_key": prof.key,
                "class_key": c.get("class_key"),
                "legend_label": c.get("label") or None,
                "match": c.get("match"),
                "stage": c.get("stage"),
                "reason": c.get("reason"),
                "unsure": bool(c.get("unsure")),
                "unsure_reasons": c.get("unsure_reasons", []),
                "verdict": verdict,
                "quality_class": result.quality.get("class"),
                "page_width_pt": page_data.get("page_w"),
                "page_height_pt": page_data.get("page_h"),
            }
            if c.get("depth_m") is not None:
                meta["depth_m"] = c["depth_m"]
                meta["volume_m3"] = c.get("volume_m3")
            rows.append(
                TakeoffMeasurement(
                    project_id=run.project_id,
                    document_id=run.document_id,
                    page=run.page,
                    type=kind,
                    group_name=(cls.label if cls else "AI takeoff (unclassified)")[:100],
                    group_color=_COLORS.get(kind, "#8B5CF6"),
                    annotation=(c.get("label") or (cls.label if cls else None) or None),
                    points=c["points"],
                    measurement_value=value,
                    measurement_unit=c.get("unit") or ("pcs" if kind == "count" else "m"),
                    count_value=c.get("count"),
                    scale_pixels_per_unit=run.scale_pixels_per_unit,
                    scale_source="inherited" if run.scale_pixels_per_unit else None,
                    source=SOURCE,
                    confidence=round(float(c.get("confidence", 0.0)), 2),
                    review_status="proposed",
                    metadata_=meta,
                    created_by=user_id,
                )
            )
        return rows

    # ── review (R15) ────────────────────────────────────────────────────────

    async def get_run(self, run_id: uuid.UUID) -> AiTakeoffRun | None:
        return await self.run_repo.get_by_id(run_id)

    async def run_rows(self, run_id: uuid.UUID) -> list[TakeoffMeasurement]:
        return await self.measurement_repo.list_proposals_for_run(run_id)

    async def accept(
        self,
        run_id: uuid.UUID,
        *,
        measurement_ids: list[str] | None,
        min_confidence: float | None,
        acknowledge_unsure: bool,
    ) -> dict[str, Any]:
        """Confirm proposals. An unsure row needs an explicit id AND ``acknowledge_unsure``."""
        wanted = {str(m) for m in measurement_ids} if measurement_ids else None
        confirmed: list[str] = []
        counts = {"skipped": 0, "unsure_skipped": 0, "blocked": 0}
        for row in await self.run_rows(run_id):
            if row.review_status != "proposed":
                continue
            mid = str(row.id)
            if wanted is not None and mid not in wanted:
                counts["skipped"] += 1
                continue
            conf = row.confidence if row.confidence is not None else 0.0
            if min_confidence is not None and conf < min_confidence:
                counts["skipped"] += 1
                continue
            m = row.metadata_ if isinstance(row.metadata_, dict) else {}
            if row.measurement_value is None:
                counts["blocked"] += 1  # no quantity yet (scale missing): nothing to bill
                continue
            if m.get("unsure") and not (acknowledge_unsure and wanted is not None):
                counts["unsure_skipped"] += 1
                continue
            await self.measurement_repo.update_fields(row.id, review_status="confirmed")
            confirmed.append(mid)
        if confirmed:
            run = await self.run_repo.get_by_id(run_id)
            if run is not None:
                await self.run_repo.update_fields(
                    run_id, accepted_count=int(run.accepted_count or 0) + len(confirmed), status="applied"
                )
        return {"confirmed": len(confirmed), "measurement_ids": confirmed, **counts}

    async def reject(self, run_id: uuid.UUID, *, measurement_ids: list[str] | None) -> dict[str, Any]:
        wanted = {str(m) for m in measurement_ids} if measurement_ids else None
        rejected = 0
        for row in await self.run_rows(run_id):
            if row.review_status != "proposed" or (wanted is not None and str(row.id) not in wanted):
                continue
            await self.measurement_repo.update_fields(row.id, review_status="rejected")
            rejected += 1
        return {"rejected": rejected}

    async def edit_candidate(
        self, run_id: uuid.UUID, measurement_id: uuid.UUID, *, class_key: str | None, annotation: str | None
    ) -> dict[str, Any]:
        """Let the reviewer name the class (and label) of one candidate; this is a human decision."""
        run = await self.run_repo.get_by_id(run_id)
        row = await self.measurement_repo.get_by_id(measurement_id)
        if run is None or row is None or (row.metadata_ or {}).get("ai_takeoff_run_id") != str(run_id):
            raise PipelineError("candidate_not_found", 404)
        if row.review_status != "proposed":
            raise PipelineError("candidate_already_decided", 409)
        meta = dict(row.metadata_ or {})
        fields: dict[str, Any] = {}
        if class_key is not None:
            prof = await self.get_profile(str(meta.get("profile_key", "")))
            cls = prof.class_by_key(class_key) if prof else None
            if cls is None:
                raise PipelineError("class_not_in_profile", 422)
            expected = {"area": "area", "count": "count", "distance": "length"}[row.type]
            if cls.geometry != expected:
                raise PipelineError("class_geometry_mismatch", 422)
            meta["class_key"] = class_key
            meta["edited_by_user"] = True
            reasons = [r for r in meta.get("unsure_reasons", []) if r != "no_class"]
            meta["unsure_reasons"] = reasons
            meta["unsure"] = bool(reasons)
            meta["verdict"] = "unsure" if reasons else "ok"
            fields["group_name"] = cls.label[:100]
            fields["measurement_unit"] = cls.resolved_unit()
            if annotation is None:
                fields["annotation"] = cls.label
        if annotation is not None:
            fields["annotation"] = annotation[:500]
        fields["metadata_"] = meta
        await self.measurement_repo.update_fields(row.id, **fields)
        return {"id": str(row.id), "class_key": meta.get("class_key"), "unsure": meta.get("unsure", False)}

    async def undo_run(self, run_id: uuid.UUID) -> dict[str, Any]:
        """Take back a whole run: every undecided or accepted row becomes rejected.

        A row already linked to a bill position is left alone and counted, because removing a
        quantity a bill depends on silently would be worse than refusing.
        """
        undone = 0
        linked = 0
        for row in await self.run_rows(run_id):
            if row.review_status == "rejected":
                continue
            if row.linked_boq_position_id:
                linked += 1
                continue
            meta = dict(row.metadata_ or {})
            meta["undone_with_run"] = True
            await self.measurement_repo.update_fields(row.id, review_status="rejected", metadata_=meta)
            undone += 1
        run = await self.run_repo.get_by_id(run_id)
        if run is not None:
            await self.run_repo.update_fields(run_id, status="undone", accepted_count=linked)
        return {"undone": undone, "kept_linked": linked}
