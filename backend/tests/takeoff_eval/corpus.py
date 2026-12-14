# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Suites over the synthetic generator plus the real-sheet slot.

Seeds are split: ``dev`` seeds are for tuning, ``holdout`` seeds are only for
gating, so a detector cannot be fitted to the numbers it is judged on.

Real sheets: drop ``<name>.pdf`` and ``<name>.truth.json`` into ``real/``. The
truth file uses the generator's schema (``scale``, ``rooms``, ``walls``,
``symbols`` with ``instances`` carrying ``x, y, diag, bbox``) and MUST carry
``"license"`` set to ``own`` (our own drawings) or ``CC0-1.0``. Anything else is
refused. An empty slot is skipped, never an error.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from . import scene

REAL_DIR = Path(__file__).parent / "real"
ALLOWED_LICENSES = {"own", "CC0-1.0"}
DEV_SEEDS = (11, 12, 13)
HOLDOUT_SEEDS = (5001, 5002)

QUICK = [p for p in scene.PRESETS if p != "huge"]


def suite_items(suite: str, split: str) -> list[tuple[str, int]]:
    seeds = DEV_SEEDS if split == "dev" else HOLDOUT_SEEDS
    if suite == "quick":
        return [(p, seeds[0]) for p in QUICK]
    if suite == "full":
        return [(p, s) for p in QUICK for s in seeds]
    if suite == "huge":
        return [("huge", seeds[0])]
    raise ValueError(f"unknown suite {suite!r}")


class RealSheetError(ValueError):
    pass


def load_real(directory: Path | None = None) -> Iterator[tuple[str, bytes, dict[str, Any]]]:
    """Yield ``(name, pdf, truth)`` for each licensed real sheet in the slot."""
    d = directory or REAL_DIR
    if not d.is_dir():
        return
    for pdf in sorted(d.glob("*.pdf")):
        tf = pdf.with_suffix(".truth.json")
        if not tf.is_file():
            raise RealSheetError(f"{pdf.name}: missing {tf.name}")
        truth = json.loads(tf.read_text(encoding="utf-8"))
        if truth.get("license") not in ALLOWED_LICENSES:
            raise RealSheetError(f"{pdf.name}: license must be one of {sorted(ALLOWED_LICENSES)}")
        truth.setdefault("tags", []).append("real")
        truth.setdefault("preset", "real")
        truth.setdefault("scene_id", pdf.stem)
        yield pdf.stem, pdf.read_bytes(), truth
