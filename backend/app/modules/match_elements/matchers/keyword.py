# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Keyword matcher - whole-word search of the cost database, for installs without a vector index.

Answers ``method="lexical"``. Scores come from the cost matcher's lexical channel (whole words, unit aware);
below ``MIN_SCORE`` a row is not a candidate, so an empty list is an honest "not found".
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.match_service.envelope import ElementEnvelope, MatchCandidate

MIN_SCORE = 0.5


class KeywordMatcher:
    name = "lexical"

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def rank(
        self,
        *,
        envelope: ElementEnvelope,
        project_id: uuid.UUID,  # noqa: ARG002 - region comes with the envelope
        catalogue_id: uuid.UUID | None = None,  # noqa: ARG002
        top_k: int = 10,
    ) -> list[MatchCandidate]:
        from app.modules.costs.matcher import match_cwicr_items  # noqa: PLC0415

        query = (envelope.description or envelope.category or "").strip()
        if not query:
            return []
        hits = await match_cwicr_items(
            self.session,
            query,
            unit=envelope.unit_hint,
            lang=envelope.source_lang,
            top_k=top_k,
            mode="lexical",
            region=envelope.project_region or None,
            source=None,
        )
        currency = (envelope.project_currency or "").strip().upper()
        return [
            MatchCandidate(
                id=h.cost_item_id,
                code=h.code,
                description=h.description,
                unit=h.unit,
                unit_rate=h.unit_rate,
                currency=h.currency,
                score=h.score,
                boosts_applied={"keyword": h.score},
                confidence_band="medium" if h.score >= 0.75 else "low",  # unmeasured: never "high"
                region_code=envelope.project_region or "",
                source="keyword",
            )
            for h in hits
            if h.score >= MIN_SCORE and (not currency or (h.currency or "").upper() == currency)
        ]
