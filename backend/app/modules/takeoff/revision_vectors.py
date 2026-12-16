"""Vector linework of PDF sheets in viewer page space, and content fingerprints (sync, run in a worker thread).

The viewer measures in page space: PDF points at scale 1, origin top-left,
y down, page rotation and crop box applied. pdfplumber already applies the
rotation, and reports its crop box in the same rotated top-left frame, so the
only correction left is the crop box origin. That mapping is the one thing
every status in :mod:`revision_diff` depends on, so it is covered by tests on
rotated and cropped fixtures.
"""

from __future__ import annotations

import hashlib
import logging
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from typing import Any

from app.modules.takeoff.revision_diff import Seg, clean_segments

logger = logging.getLogger(__name__)

#: Beyond this many drawing objects on one page the extraction stops and the page is flagged truncated.
MAX_OBJECTS_PER_PAGE = 400_000
#: Rectangles thinner than this are strokes drawn as filled boxes; they become their centre line.
THIN_RECT = 1.2

_CACHE_MAX = 16
_cache: OrderedDict[tuple[str, int], tuple[list[Seg], bool]] = OrderedDict()
_cache_lock = Lock()


def file_sha256(path: str | Path | None = None, data: bytes | None = None) -> str:
    """Hex SHA-256 of a file (streamed) or of in-memory bytes."""
    h = hashlib.sha256()
    if data is not None:
        h.update(data)
    elif path is not None:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    else:
        raise ValueError("path or data required")
    return h.hexdigest()


def segments_fingerprint(segs: list[Seg], quantum: float = 0.5) -> str:
    """Stable hash of a page's linework, tolerant of re-saves and of line order.

    Endpoints are snapped to ``quantum`` points and each line is stored
    direction-free, so byte-level re-exports of the same drawing hash equal
    while any real redraw does not.
    """
    q = 1.0 / quantum
    keys = []
    for a, b, c, d in clean_segments(segs):
        p1, p2 = (round(a * q), round(b * q)), (round(c * q), round(d * q))
        if p2 < p1:
            p1, p2 = p2, p1
        keys.append((p1, p2))
    h = hashlib.sha256()
    for k in sorted(keys):
        h.update(repr(k).encode())
    return h.hexdigest()


def _page_segments(page: Any) -> tuple[list[Seg], bool]:
    ox, oy = 0.0, 0.0
    box = getattr(page, "cropbox", None)
    if box and len(box) == 4:
        ox, oy = float(box[0]), float(box[1])
    out: list[Seg] = []
    seen = 0
    truncated = False

    def add_poly(pts: list[Any], closed: bool = False) -> None:
        xy = [(float(p[0]) - ox, float(p[1]) - oy) for p in pts if p is not None and len(p) >= 2]
        for i in range(len(xy) - 1):
            out.append((xy[i][0], xy[i][1], xy[i + 1][0], xy[i + 1][1]))
        if closed and len(xy) > 2:
            out.append((xy[-1][0], xy[-1][1], xy[0][0], xy[0][1]))

    for obj in page.lines:
        seen += 1
        pts = obj.get("pts") or [(obj["x0"], obj["top"]), (obj["x1"], obj["bottom"])]
        add_poly(pts)
    for obj in page.curves:
        seen += 1
        add_poly(obj.get("pts") or [], closed=False)
        if seen > MAX_OBJECTS_PER_PAGE:
            truncated = True
            break
    if not truncated:
        for obj in page.rects:
            seen += 1
            if seen > MAX_OBJECTS_PER_PAGE:
                truncated = True
                break
            x0, x1, top, bottom = (float(obj[k]) for k in ("x0", "x1", "top", "bottom"))
            w, h = x1 - x0, bottom - top
            if min(w, h) <= THIN_RECT:
                if w >= h:
                    cy = (top + bottom) / 2
                    add_poly([(x0, cy), (x1, cy)])
                else:
                    cx = (x0 + x1) / 2
                    add_poly([(cx, top), (cx, bottom)])
            else:
                add_poly([(x0, top), (x1, top), (x1, bottom), (x0, bottom)], closed=True)
    return clean_segments(out), truncated


def extract_page_segments(
    pdf_path: str | Path,
    pages: list[int],
    *,
    cache_key: str | None = None,
) -> dict[int, tuple[list[Seg], bool]]:
    """``{page: (segments, truncated)}`` for 1-based ``pages`` in viewer page space.

    A page that cannot be parsed maps to an empty list (the caller reports the
    sheet as having no vector data rather than failing the whole compare).
    """
    import pdfplumber  # noqa: PLC0415 - heavy, only needed here

    result: dict[int, tuple[list[Seg], bool]] = {}
    todo: list[int] = []
    for n in pages:
        hit = None
        if cache_key:
            with _cache_lock:
                hit = _cache.get((cache_key, n))
                if hit is not None:
                    _cache.move_to_end((cache_key, n))
        if hit is not None:
            result[n] = hit
        else:
            todo.append(n)
    if not todo:
        return result
    with pdfplumber.open(str(pdf_path)) as doc:
        total = len(doc.pages)
        for n in todo:
            if n < 1 or n > total:
                result[n] = ([], False)
                continue
            page = doc.pages[n - 1]
            try:
                result[n] = _page_segments(page)
            except Exception:  # noqa: BLE001 - one bad page must not sink the compare
                logger.warning("takeoff.revision_vectors page %s of %s unreadable", n, pdf_path, exc_info=True)
                result[n] = ([], False)
            finally:
                page.flush_cache()
            if cache_key:
                with _cache_lock:
                    _cache[(cache_key, n)] = result[n]
                    while len(_cache) > _CACHE_MAX:
                        _cache.popitem(last=False)
    return result
