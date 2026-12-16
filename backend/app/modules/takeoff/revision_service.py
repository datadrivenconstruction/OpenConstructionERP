"""Revision analysis orchestration: sheet pairs, linework diff, timeline, ledger (async, DB-aware).

The CPU-heavy parts (PDF linework extraction and the diff) run in a worker
thread behind a one-at-a-time gate, so a big sheet never stalls the event loop
or competes with a second big sheet for memory. Results are cached by file
identity, so flipping between overlay, side-by-side and ledger re-reads nothing.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any

from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.modules.takeoff import revision_diff as rd
from app.modules.takeoff import revision_timeline as tl
from app.modules.takeoff import revision_vectors as rv
from app.modules.takeoff.revision_ledger import build_ledger

logger = logging.getLogger(__name__)

_GATE = asyncio.Semaphore(1)
_RESULTS: OrderedDict[str, dict[str, Any]] = OrderedDict()
_RESULTS_MAX = 24
#: Pieces sent to the overlay per side and page; the totals are always exact.
OVERLAY_PIECE_LIMIT = 6000


def _file_key(doc: Any) -> str | None:
    path = getattr(doc, "file_path", None)
    if not path:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    sha = (getattr(doc, "metadata_", None) or {}).get("content_sha256")
    return f"{doc.id}:{sha or ''}:{st.st_size}:{int(st.st_mtime)}"


def _measurement_dict(m: Any) -> dict[str, Any]:
    return {"id": str(m.id), "type": m.type, "points": list(m.points or [])}


def _compute_page(
    old_path: str,
    old_page: int,
    old_key: str,
    new_path: str,
    new_page: int,
    new_key: str,
    transform: tuple[float, float, float] | None,
    measurements: list[dict[str, Any]],
) -> dict[str, Any]:
    old_segs, old_trunc = rv.extract_page_segments(old_path, [old_page], cache_key=old_key)[old_page]
    new_segs, new_trunc = rv.extract_page_segments(new_path, [new_page], cache_key=new_key)[new_page]
    fp_old, fp_new = rv.segments_fingerprint(old_segs), rv.segments_fingerprint(new_segs)
    result = rd.analyze_page(old_segs, new_segs, measurements, transform=transform)
    result["identical_content"] = bool(old_segs) and fp_old == fp_new
    result["truncated"] = old_trunc or new_trunc
    result["old_segments"], result["new_segments"] = len(old_segs), len(new_segs)
    return result


async def analyze_page_pair(
    old_doc: Any,
    old_page: int,
    new_doc: Any,
    new_page: int,
    transform: tuple[float, float, float] | None,
    measurements: list[Any],
) -> dict[str, Any] | None:
    """Analysis of one matched sheet pair, or None when either file is unavailable."""
    old_key, new_key = _file_key(old_doc) if old_doc else None, _file_key(new_doc) if new_doc else None
    if not old_key or not new_key:
        return None
    ms = [_measurement_dict(m) for m in measurements]
    digest = hashlib.sha1(
        json.dumps([old_key, new_key, old_page, new_page, transform, ms], sort_keys=True, default=str).encode()
    ).hexdigest()
    hit = _RESULTS.get(digest)
    if hit is not None:
        _RESULTS.move_to_end(digest)
        return hit
    async with _GATE:
        try:
            result = await asyncio.to_thread(
                _compute_page,
                str(old_doc.file_path),
                old_page,
                old_key,
                str(new_doc.file_path),
                new_page,
                new_key,
                transform,
                ms,
            )
        except Exception:  # noqa: BLE001 - a sheet that cannot be read is reported as having no vector data
            logger.warning("takeoff.revision analyze failed for %s -> %s", old_key, new_key, exc_info=True)
            return None
    _RESULTS[digest] = result
    while len(_RESULTS) > _RESULTS_MAX:
        _RESULTS.popitem(last=False)
    return result


def _transform_of(aligned: Any, old_page: int) -> tuple[float, float, float] | None:
    t = aligned.transforms.get(old_page)
    return (t.scale, t.dx, t.dy) if t is not None and t.ok else None


async def geometry_verdicts(
    aligned: Any, from_doc: Any, to_doc: Any, measurements: list[Any]
) -> dict[str, dict[str, Any]]:
    """``{measurement_id: verdict}`` for the measurements whose sheets have a counterpart and vector data."""
    by_page: dict[int, list[Any]] = {}
    for m in measurements:
        by_page.setdefault(m.page or 1, []).append(m)
    out: dict[str, dict[str, Any]] = {}
    for old_page, ms in sorted(by_page.items()):
        match = aligned.matches.get(old_page)
        if match is None or match.new is None:
            continue
        res = await analyze_page_pair(from_doc, old_page, to_doc, match.new, _transform_of(aligned, old_page), ms)
        if res is None or not res["vector"]:
            continue
        for c in res["changes"]:
            out[c.measurement_id] = c.as_dict()
    return out


async def resolve_takeoff_doc(service: Any, project_id: uuid.UUID, source_id: str | None, doc: Any) -> Any:
    """The takeoff row carrying the PDF for a revision (a Project Files id maps through ``source_document_id``)."""
    if doc is not None or not source_id:
        return doc
    return await service.repo.get_by_source_document_id(source_id, project_id=project_id)


async def analyze_revisions(
    service: Any,
    project_id: uuid.UUID,
    from_document_id: str,
    to_document_id: str,
    *,
    align: str = "auto",
    page_map: dict[int, int] | None = None,
) -> dict[str, Any]:
    """Per sheet: linework totals; per measurement: unchanged / affected / moved / removed with a suggestion."""
    from fastapi import HTTPException, status  # noqa: PLC0415

    from app.modules.takeoff import carry_over as co  # noqa: PLC0415
    from app.modules.takeoff.service import MAX_COMPARE_MEASUREMENTS  # noqa: PLC0415

    if from_document_id == to_document_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=translate("errors.takeoff_pick_two_revisions", locale=get_locale()),
        )
    session = service.session
    from_source, from_doc = await co._source_document_id(session, from_document_id, project_id)  # noqa: SLF001
    to_source, to_doc = await co._source_document_id(session, to_document_id, project_id)  # noqa: SLF001
    link = await co.revision_link(session, from_source, to_source)
    aligned = await co.build_alignment(
        session, from_source, from_doc, to_source, to_doc, align=align, page_map=page_map
    )
    from_file = await resolve_takeoff_doc(service, project_id, from_source, from_doc)
    to_file = await resolve_takeoff_doc(service, project_id, to_source, to_doc)
    rows = await service.measurement_repo.list_all_for_document(
        project_id, from_document_id, max_rows=MAX_COMPARE_MEASUREMENTS
    )
    rows = [m for m in rows if (m.review_status or co.CONFIRMED) == co.CONFIRMED]
    by_page: dict[int, list[Any]] = {}
    for m in rows:
        by_page.setdefault(m.page or 1, []).append(m)

    labels = {
        str(m.id): {"type": m.type, "group_name": m.group_name, "label": m.annotation, "unit": m.measurement_unit}
        for m in rows
    }
    pages: list[dict[str, Any]] = []
    changes: list[dict[str, Any]] = []
    for match in aligned.matches.values():
        entry: dict[str, Any] = {
            "old": match.old,
            "new": match.new,
            "score": round(match.score, 3),
            "method": match.method,
        }
        if match.new is None:
            entry["state"] = "missing"
            changes += [
                {
                    "measurement_id": str(m.id),
                    "page_old": match.old,
                    "status": rd.REMOVED,
                    "basis": "sheet",
                    "action": "remove",
                    "reason": "sheet_missing",
                    "confidence": 0.9,
                    "points_after": [],
                }
                for m in by_page.get(match.old, [])
            ]
            pages.append(entry)
            continue
        res = await analyze_page_pair(
            from_file, match.old, to_file, match.new, _transform_of(aligned, match.old), by_page.get(match.old, [])
        )
        if res is None or not res["vector"]:
            entry["state"] = "no_vector"
            pages.append(entry)
            continue
        d: rd.LineworkDiff = res["diff"]
        entry |= {
            "state": "identical" if res["identical_content"] or d.identical else "changed",
            "removed_pieces": len(d.removed),
            "added_pieces": len(d.added),
            "removed_length": round(sum(rd._len(s) for s in d.removed), 1),  # noqa: SLF001
            "added_length": round(sum(rd._len(s) for s in d.added), 1),
            "transform": res["transform"],
            "truncated": res["truncated"] or d.truncated,
        }
        pages.append(entry)
        changes += [{**c.as_dict(), "page_old": match.old, "page_new": match.new} for c in res["changes"]]
    for c in changes:
        c.update(labels.get(c["measurement_id"], {}))

    summary = dict.fromkeys((rd.UNCHANGED, rd.AFFECTED, rd.MOVED, rd.REMOVED), 0)
    for c in changes:
        summary[c["status"]] = summary.get(c["status"], 0) + 1
    return {
        "revision_link": link,
        "pages": pages,
        "changes": changes,
        "summary": summary | {"unverifiable": sum(1 for c in changes if c.get("basis") == rd.BASIS_NONE)},
        "vector_available": any(p.get("state") in ("changed", "identical") for p in pages),
    }


async def page_diff(
    service: Any,
    project_id: uuid.UUID,
    from_document_id: str,
    to_document_id: str,
    old_page: int,
    *,
    align: str = "auto",
    page_map: dict[int, int] | None = None,
) -> dict[str, Any]:
    """Changed linework of one sheet pair for the overlay (pieces capped, totals exact)."""
    from app.modules.takeoff import carry_over as co  # noqa: PLC0415

    session = service.session
    from_source, from_doc = await co._source_document_id(session, from_document_id, project_id)  # noqa: SLF001
    to_source, to_doc = await co._source_document_id(session, to_document_id, project_id)  # noqa: SLF001
    aligned = await co.build_alignment(
        session, from_source, from_doc, to_source, to_doc, align=align, page_map=page_map
    )
    match = aligned.matches.get(old_page)
    if match is None or match.new is None:
        return {"old": old_page, "new": None, "state": "missing"}
    from_file = await resolve_takeoff_doc(service, project_id, from_source, from_doc)
    to_file = await resolve_takeoff_doc(service, project_id, to_source, to_doc)
    res = await analyze_page_pair(from_file, old_page, to_file, match.new, _transform_of(aligned, old_page), [])
    if res is None or not res["vector"]:
        return {"old": old_page, "new": match.new, "state": "no_vector"}
    return {
        "old": old_page,
        "new": match.new,
        "state": "identical" if res["identical_content"] or res["diff"].identical else "changed",
        "transform": res["transform"],
        "diff": res["diff"].as_dict(limit=OVERLAY_PIECE_LIMIT),
        "diagonal": round(res["diagonal"], 2),
    }


async def delta_ledger(
    service: Any, project_id: uuid.UUID, from_document_id: str, to_document_id: str
) -> dict[str, Any]:
    """Quantity deltas per condition and money per BOQ position between two revisions."""
    payload = await service.compare_documents(project_id, from_document_id, to_document_id)
    rows = payload["measurement_rows"]
    pids = {r["linked_boq_position_id"] for r in rows if r.get("linked_boq_position_id")}
    positions = await service._positions_for_compare(pids)  # noqa: SLF001
    rates: dict[str, tuple[Any, str | None]] = {}
    for pid in pids:
        rates[pid] = await service._resolve_position_rate(pid, project_id)  # noqa: SLF001
    ledger = build_ledger(rows, positions, rates)
    ledger["truncated"] = bool(payload["summary"].get("truncated"))
    ledger["from_document_id"] = from_document_id
    ledger["to_document_id"] = to_document_id
    return ledger


async def project_timeline(service: Any, project_id: uuid.UUID, *, backfill_limit: int = 25) -> dict[str, Any]:
    """Series and numbered versions of every drawing in the project, with content hashes (legacy files backfilled)."""
    docs = await service.repo.list_for_user(uuid.UUID(int=0), project_id=project_id, limit=2000)
    items: list[dict[str, Any]] = []
    backfilled = 0
    for d in docs:
        meta = dict(d.metadata_ or {})
        sha = meta.get("content_sha256")
        if not sha and d.file_path and backfilled < backfill_limit:
            try:
                sha = await asyncio.to_thread(rv.file_sha256, Path(d.file_path))
            except OSError:
                sha = None
            if sha:
                meta["content_sha256"] = sha
                await service.repo.update_fields(d.id, metadata_=meta)
                backfilled += 1
        items.append(
            {
                "id": str(d.id),
                "filename": d.filename,
                "created_at": d.created_at.isoformat() if getattr(d, "created_at", None) else None,
                "pages": d.pages,
                "sha256": sha,
                "source_document_id": d.source_document_id,
            }
        )
    return {"series": tl.build_timeline(items), "documents": len(items)}
