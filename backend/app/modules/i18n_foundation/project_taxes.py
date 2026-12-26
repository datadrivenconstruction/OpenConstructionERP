# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The sales taxes of a project's market, as the components a document prints.

Rates come from the tax registry, short names from ``core/country_data/tax_component_labels.json``.
A country absent from that file answers with nothing, so its documents keep their single rate.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tax_components import charged_on_works, countries_with_components, label_for, rate_text

logger = logging.getLogger(__name__)


async def market_tax_components(
    session: AsyncSession,
    country: str | None,
    subdivision: str | None,
    *,
    on: date,
    locale: str | None,
) -> list[dict[str, str]]:
    """The taxes in force for a place on a date, empty when the registry cannot say.

    A tax charged on top of another one is left out of this list form (its base is not the pre-tax
    amount), and with it the whole answer: a partial list would understate the tax.
    """
    code = (country or "").strip().upper()
    if code not in countries_with_components():
        return []
    from app.modules.i18n_foundation.service import I18nFoundationService

    try:
        found = await I18nFoundationService(session).resolve_tax_rate(code, subdivision or None, on.isoformat())
    except HTTPException:
        logger.warning("tax registry of %s contradicts itself, no taxes suggested", code)
        return []
    if not found.resolved or any(c.base != "consideration" for c in found.components):
        return []
    return [
        {
            "code": c.tax_code or "",
            "label": label_for(code, c.tax_code or "", locale, c.tax_name)[:30],
            "rate": rate_text(c.rate_pct),
        }
        for c in found.components
        if charged_on_works(code, c.tax_code or "")
    ]


async def project_tax_components(
    session: AsyncSession, project: Any, *, on: date, locale: str | None
) -> list[dict[str, str]]:
    """The taxes a project charges: its own rate when it sets one, else its market's."""
    own = str(getattr(project, "default_vat_rate", None) or "").strip()
    if own:
        return [{"code": "", "label": "", "rate": rate_text(own)}]
    return await market_tax_components(session, project.country_code, project.subdivision_code, on=on, locale=locale)
