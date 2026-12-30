# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""One call from a PDF to the sheet graph, schedules, tag counts and proposals.

Runs in the extraction worker process (``worker.py``), never on the API event
loop. Pages are read one by one; only words and small shapes are kept for the
tag pass, rule geometry is dropped as soon as the tables are built.

Scans: a page with no text layer is handed to ``ocr_provider`` when one is
given (a callable taking the 1-based page number and returning a ``Page`` built
with ``reader.page_from_words``), so the OCR lane feeds the same pipeline.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from app.modules.takeoff.schedules.classify import Schedule, build_schedule
from app.modules.takeoff.schedules.geometry import Box, Page
from app.modules.takeoff.schedules.grid import find_tables
from app.modules.takeoff.schedules.hardware import expand, parse_sets
from app.modules.takeoff.schedules.proposals import build_proposals
from app.modules.takeoff.schedules.reader import read_pdf_pages
from app.modules.takeoff.schedules.sheets import (
    SheetNode,
    build_node,
    find_links,
    resolve_links,
    title_block_region,
)
from app.modules.takeoff.schedules.tags import MarkCount, TagHit, count_by_mark, find_tags, mark_key

RESULT_VERSION = 1
MAX_WORDS_FOR_TAGS = 2_500_000

OcrProvider = Callable[[int], Page | None]


def analyze_pages(
    pages: Any,
    *,
    overrides: dict[str, Any] | None = None,
    ocr_provider: OcrProvider | None = None,
    filename: str | None = None,
) -> dict[str, Any]:
    """Analyse an iterable of ``Page`` records. ``overrides`` maps schedule id to its user overrides."""
    t0 = time.monotonic()
    ov = overrides or {}
    nodes: list[SheetNode] = []
    schedules: list[Schedule] = []
    links = []
    kept: list[tuple[Page, list[Box]]] = []
    total_words = 0
    unread: list[dict[str, Any]] = []
    for page in pages:
        if not page.words and ocr_provider is not None:
            ocr_page = ocr_provider(page.number)
            if ocr_page is not None:
                page = ocr_page
        tables = find_tables(page)
        page_sched: list[Schedule] = []
        for i, t in enumerate(tables):
            s = build_schedule(t, i, ov.get(f"p{page.number}-t{i}"))
            if s is not None:
                page_sched.append(s)
        schedules.extend(page_sched)
        boxes = [Box(*s.box) for s in page_sched]
        node = build_node(page, [s.id for s in page_sched], boxes, filename if page.number == 1 else None)
        nodes.append(node)
        tb = title_block_region(page)
        links.extend(find_links(page, node.number.value if node.number else None, [tb] + boxes))
        page.segments = []
        if page.unread:
            unread.append({"page": page.number, "reason": page.unread})
        total_words += len(page.words)
        kept.append((page, [tb, *boxes]))
    resolve_links(links, nodes)

    # tags: marks of door and window schedules looked for on the sheets that are not schedule sheets
    marks: set[str] = set()
    for s in schedules:
        if s.kind in ("door", "window"):
            marks.update(r.text("mark") for r in s.rows if r.text("mark"))
    hits: list[TagHit] = []
    tag_pages_skipped = 0
    if marks and total_words <= MAX_WORDS_FOR_TAGS:
        sched_pages = {s.page for s in schedules if s.kind in ("door", "window", "hardware", "finish", "room")}
        by_page = {n.page: n for n in nodes}
        for page, exclude in kept:
            node = by_page[page.number]
            # a sheet that is mostly a schedule has no plan on it to count
            if page.number in sched_pages and node.kind == "schedule":
                continue
            hits.extend(find_tags(page, marks, exclude))
    elif marks:
        tag_pages_skipped = len(kept)
    counts: dict[str, MarkCount] = count_by_mark(hits)

    sets = parse_sets(schedules)
    door_counts: dict[str, int] = {}
    door_sets: dict[str, str] = {}
    by_key = {mark_key(k): v for k, v in counts.items()}
    for s in schedules:
        if s.kind != "door":
            continue
        for row in s.rows:
            m = row.text("mark")
            if not m:
                continue
            qv = row.by_role("qty")
            n = (
                by_key[mark_key(m)].counted
                if mark_key(m) in by_key and by_key[mark_key(m)].counted
                else ((qv.parsed or {}).get("n") if qv else None)
            )
            if n:
                door_counts[m] = door_counts.get(m, 0) + int(n)
            hw = row.text("hardware_set")
            if hw:
                door_sets[m] = hw
    hw_lines = expand(door_counts, door_sets, sets) if sets else []
    proposals = build_proposals(schedules, counts, hw_lines)

    return {
        "version": RESULT_VERSION,
        "page_count": len(nodes),
        "unread_pages": unread,
        "sheets": [n.to_dict() for n in nodes],
        "schedules": [s.to_dict() for s in schedules],
        "links": [ln.to_dict() for ln in links],
        "tags": {k: v.to_dict() for k, v in counts.items()},
        "hardware": {
            "sets": {
                k: {"id": v.id, "items": [{"name": i.name, "qty": i.qty, "finish": i.finish} for i in v.items]}
                for k, v in sets.items()
            },
            "lines": hw_lines,
        },
        "proposals": proposals,
        "stats": {
            "seconds": round(time.monotonic() - t0, 3),
            "words": total_words,
            "schedules": len(schedules),
            "tag_pages_skipped": tag_pages_skipped,
        },
    }


def analyze_pdf(
    path: str,
    *,
    max_pages: int | None = None,
    overrides: dict[str, Any] | None = None,
    ocr_provider: OcrProvider | None = None,
    filename: str | None = None,
    budget_s: float | None = None,
) -> dict[str, Any]:
    deadline = None if budget_s is None else time.monotonic() + budget_s
    return analyze_pages(
        read_pdf_pages(path, max_pages=max_pages, deadline=deadline),
        overrides=overrides,
        ocr_provider=ocr_provider,
        filename=filename,
    )
