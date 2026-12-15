# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Trade wizard templates: the sections and subsections of a new estimate.

The data lives in ``app/core/country_data/boq_trade_templates.json``. Templates
under ``neutral`` are offered in every market; the ones under ``countries`` are
offered only when the caller names that country, so a market whose data does
not contribute a template never sees it. No database and no HTTP in here.

A template carries structure only. Prices come from the estimate the user
builds on it, never from the template.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DATA_PATH = Path(__file__).resolve().parents[2] / "core" / "country_data" / "boq_trade_templates.json"

RULE_ORDINAL_UNIQUE = "boq.trade_template.ordinal_unique"
RULE_HAS_SECTIONS = "boq.trade_template.has_sections"
RULE_SECTION_DESCRIBED = "boq.trade_template.section_described"


@dataclass(frozen=True)
class TradeSubsection:
    """A second-level row of a trade template."""

    ordinal: str
    description: str


@dataclass(frozen=True)
class TradeSection:
    """A top-level row of a trade template with its subsections."""

    ordinal: str
    description: str
    subsections: tuple[TradeSubsection, ...]


@dataclass(frozen=True)
class TradeTemplate:
    """One wizard template."""

    id: str
    name: str
    description: str
    standard: str
    icon: str
    country: str | None
    sections: tuple[TradeSection, ...]

    @property
    def section_count(self) -> int:
        """Number of top-level sections."""
        return len(self.sections)

    @property
    def subsection_count(self) -> int:
        """Number of subsections over all sections."""
        return sum(len(s.subsections) for s in self.sections)


def _parse(raw: dict[str, Any], country: str | None) -> TradeTemplate:
    sections = tuple(
        TradeSection(
            ordinal=str(row[0]),
            description=str(row[1]),
            subsections=tuple(TradeSubsection(str(sub[0]), str(sub[1])) for sub in (row[2] if len(row) > 2 else [])),
        )
        for row in raw.get("sections", [])
    )
    return TradeTemplate(
        id=str(raw["id"]),
        name=str(raw.get("name", raw["id"])),
        description=str(raw.get("description", "")),
        standard=str(raw.get("standard", "")),
        icon=str(raw.get("icon", "FileText")),
        country=country,
        sections=sections,
    )


@lru_cache(maxsize=1)
def _load() -> tuple[TradeTemplate, ...]:
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    out = [_parse(raw, None) for raw in data.get("neutral", [])]
    for country, rows in (data.get("countries") or {}).items():
        out.extend(_parse(raw, str(country).upper()) for raw in rows)
    return tuple(out)


def list_trade_templates(country: str | None = None) -> list[TradeTemplate]:
    """Templates visible in a market: every neutral one plus the ones of ``country``."""
    wanted = (country or "").strip().upper() or None
    return [t for t in _load() if t.country is None or t.country == wanted]


def get_trade_template(template_id: str, country: str | None = None) -> TradeTemplate | None:
    """One template by id, or ``None`` when the market does not carry it."""
    return next((t for t in list_trade_templates(country) if t.id == template_id), None)


def check_template(template: TradeTemplate) -> list[dict[str, str]]:
    """Findings against a template; empty when it is sound.

    Every ordinal must be unique across the whole template, because the
    estimate built from it keeps one ordinal per row.
    """
    findings: list[dict[str, str]] = []
    if not template.sections:
        findings.append({"rule_id": RULE_HAS_SECTIONS, "template": template.id})
    seen: set[str] = set()
    for section in template.sections:
        rows = [(section.ordinal, section.description), *((s.ordinal, s.description) for s in section.subsections)]
        for ordinal, description in rows:
            if not description.strip():
                findings.append({"rule_id": RULE_SECTION_DESCRIBED, "template": template.id, "ordinal": ordinal})
            if ordinal in seen:
                findings.append({"rule_id": RULE_ORDINAL_UNIQUE, "template": template.id, "ordinal": ordinal})
            seen.add(ordinal)
    return findings
