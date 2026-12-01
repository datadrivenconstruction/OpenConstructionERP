# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Citation strings per country convention, read from ``country_data/norm_citation.json``."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

COUNTRY_DATA = Path(__file__).resolve().parents[2] / "core" / "country_data"
CITATION_FILE = COUNTRY_DATA / "norm_citation.json"
PRESETS_DIR = COUNTRY_DATA / "norms"


@lru_cache(maxsize=1)
def _formats() -> dict[str, Any]:
    return json.loads(CITATION_FILE.read_text(encoding="utf-8"))


def format_citation(*, country: str, code: str, edition: str, number: str, title: str = "") -> str:
    """Cite a clause the way the document's country writes it.

    ``RU`` codes carry their year (``СП 63.13330.2018``), so their pattern
    omits the edition; a pattern without the edition is used whenever the
    document has none.
    """
    formats = _formats()
    spec = formats.get((country or "").upper()) or formats["default"]
    pattern = spec["pattern"] if edition else spec["pattern_no_edition"]
    return pattern.format(code=code, edition=edition, number=number, title=title).strip()


def deep_link(document_id: object, clause_id: object | None = None) -> str:
    """Frontend route of a document or one of its clauses."""
    base = f"/norms-registry?document={document_id}"
    return f"{base}&clause={clause_id}" if clause_id else base


__all__ = ["CITATION_FILE", "PRESETS_DIR", "deep_link", "format_citation"]
