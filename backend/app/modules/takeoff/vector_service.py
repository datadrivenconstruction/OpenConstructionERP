# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Symbol search over a stored takeoff PDF, run off the event loop.

Reading a page and matching are CPU work in numpy, so both run in a worker
thread; the parsed page is kept in a small LRU keyed by file identity so a
second search on the same sheet (another symbol, a changed tolerance) skips
extraction. Nothing is persisted: the caller reviews the hits and confirms them
through the ordinary measurement endpoints.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.modules.takeoff.vector import extract, symbols
from app.modules.takeoff.vector.model import VectorPage

logger = logging.getLogger(__name__)

_CACHE_MAX = 4
_cache: OrderedDict[tuple[str, int, int, int], VectorPage] = OrderedDict()
_lock = threading.Lock()
_search_gate = asyncio.Semaphore(2)  # one search is memory heavy on a big sheet


def _page_for(path: Path, page_index: int) -> VectorPage:
    st = path.stat()
    key = (str(path), page_index, st.st_mtime_ns, st.st_size)
    with _lock:
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
            return hit
    try:
        vp = extract.extract_page(path, page_index)
    except Exception:
        logger.exception("takeoff.symbol_search failed to read %s page %s", path.name, page_index + 1)
        raise HTTPException(
            status_code=422, detail=translate("errors.takeoff_page_unreadable", locale=get_locale())
        ) from None
    with _lock:
        _cache[key] = vp
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)
    return vp


def _search(
    path: Path, page: int, box: list[float] | None, click: list[float] | None, params: symbols.SearchParams
) -> dict[str, Any]:
    vp = _page_for(path, page - 1)
    if vp.n_segments == 0:
        return {
            "hits": [],
            "groups": [],
            "seed_found": False,
            "seed_bbox": None,
            "note": "no_vector_layer",
            "stats": {},
        }
    if box is not None:
        seed = symbols.seed_from_box(vp, (box[0], box[1], box[2], box[3]))
    elif click is not None:
        seed = symbols.seed_from_click(vp, click[0], click[1])
    else:
        seed = None
    if seed is None:
        return {
            "hits": [],
            "groups": [],
            "seed_found": False,
            "seed_bbox": None,
            "note": "no_symbol_at_point",
            "stats": {},
        }
    return symbols.find_symbols(vp, seed, params).to_dict()


async def search_symbols(
    path: Path,
    page: int,
    *,
    box: list[float] | None,
    click: list[float] | None,
    params: symbols.SearchParams,
) -> dict[str, Any]:
    async with _search_gate:
        out = await asyncio.to_thread(_search, path, page, box, click, params)
    out["page"] = page
    return out
