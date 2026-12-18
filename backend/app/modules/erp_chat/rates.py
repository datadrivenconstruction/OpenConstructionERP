# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Cost database rates for the chat: finding them, citing them, and refusing a price without a source.

A price the assistant proposes must come from a cost database row the person may read, or from
a number the person wrote. Everything here reads as that person (``cost_scope``), and every rate
is taken from the row itself, so the model never supplies the number it cites.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

MAX_RATES = 12
#: Most resource rows one proposal may add.
MAX_RESOURCES = 40
RESOURCE_TYPES = frozenset({"material", "labor", "equipment", "operator", "subcontractor", "other"})

_SPACES = r"\s\u00a0\u202f'"
_NUMBER = re.compile(rf"\d[\d.,{_SPACES}]*\d|\d")


def _dec(value: Any) -> Decimal | None:
    try:
        out = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return out if out.is_finite() else None


def rate_per_unit(item: Any) -> Decimal:
    """The item's rate per its own unit; a section priced by mass is converted with its linear mass."""
    rate = _dec(item.rate) or Decimal(0)
    basis = (getattr(item, "mass_basis", "") or "").strip().lower()
    mass = _dec(getattr(item, "mass_per_unit", None))
    if basis in ("t", "kg") and mass:
        return mass * rate / (1000 if basis == "t" else 1)
    return rate


def costs_link(item: Any) -> str:
    """The cost database page showing this row."""
    params = {k: v for k, v in (("q", item.code), ("region", item.region)) if v}
    return f"/costs?{urlencode(params)}" if params else "/costs"


def rate_text(item: Any) -> str:
    """``"12.50 EUR/m2"``."""
    rate = rate_per_unit(item).quantize(Decimal("0.01"))
    return f"{rate} {item.currency or ''}".strip() + (f"/{item.unit}" if item.unit else "")


def source_text(item: Any) -> str:
    """One line naming the row a price comes from."""
    parts = (item.code, " ".join(str(item.description or "").split())[:80], rate_text(item), item.region)
    return " · ".join(str(p) for p in parts if p)


async def _semantic_ids(session: AsyncSession, query: str, region: str | None) -> list[str]:
    from app.core import cost_scope
    from app.core.vector import encode_texts, vector_search

    def run() -> list[dict[str, Any]]:
        return vector_search(encode_texts([query])[0], region=region, limit=8)

    hits = await cost_scope.visible_hits(session, await asyncio.to_thread(run))
    return [str(h.get("id")) for h in hits if h.get("id")]


async def find_rates(
    session: AsyncSession, user_id: str, query: str, *, region: str | None = None, unit: str | None = None
) -> list[Any]:
    """Cost database rows for a plain-language query, best first: text match, then meaning, then keywords."""
    from app.core import cost_scope
    from app.modules.costs.matcher import match_cwicr_items
    from app.modules.costs.models import CostItem
    from app.modules.costs.repository import CostItemRepository

    ids: list[str] = []
    with cost_scope.caller_scope(user_id):
        try:
            async with session.begin_nested():
                matches = await match_cwicr_items(
                    session, query, unit=unit, region=region, mode="hybrid", top_k=8, source=None
                )
            ids += [m.cost_item_id for m in matches]
        except Exception:
            logger.warning("erp_chat: cost match failed", exc_info=True)
        try:
            async with session.begin_nested():
                ids += await _semantic_ids(session, query, region)
        except Exception:  # no vector index installed: the text search stands on its own
            logger.debug("erp_chat: semantic cost search unavailable", exc_info=True)
        if len(set(ids)) < 5:
            found, _, _ = await CostItemRepository(session).search(q=query, region=region, limit=MAX_RATES)
            ids += [str(i.id) for i in found]
        keys = []
        for raw in dict.fromkeys(ids):
            try:
                keys.append(uuid.UUID(raw))
            except ValueError:
                continue
        if not keys:
            return []
        stmt = select(CostItem).where(CostItem.id.in_(keys), CostItem.is_active.is_(True))
        rows = (await session.execute(stmt)).scalars().all()
    by_id = {str(r.id): r for r in rows if not region or (r.region or "") == region}
    return [by_id[str(k)] for k in keys if str(k) in by_id][:MAX_RATES]


async def cost_item(session: AsyncSession, user_id: Any, ref: Any, *, region: str | None = None) -> Any | None:
    """The row named by id or code, or ``None`` when it does not exist or is not the person's to read.

    A code can exist in several regions: the asked region wins, and a code that stays ambiguous
    names no row, because picking one would pick a price.
    """
    from app.core import cost_scope
    from app.modules.costs.models import CostItem

    text = str(ref or "").strip()[:100]
    if not text:
        return None
    try:
        where = CostItem.id == uuid.UUID(text)
    except ValueError:
        where = CostItem.code == text
    with cost_scope.caller_scope(user_id):
        stmt = select(CostItem).where(where, CostItem.is_active.is_(True)).limit(60)
        found = list((await session.execute(stmt)).scalars())
    if len(found) > 1:
        found = [r for r in found if region and (r.region or "") == region]
    return found[0] if len(found) == 1 else None


def typed_numbers(text: str) -> set[Decimal]:
    """Every number written in ``text``, read with either decimal mark."""
    out: set[Decimal] = set()
    for raw in _NUMBER.findall(text or ""):
        compact = re.sub(rf"[{_SPACES}]", "", raw)
        # "90 120" may be two numbers rather than one with a thousands space.
        for part in {compact, *re.split(rf"[{_SPACES}]+", raw)}:
            clean = part.strip(".,")
            for form in (clean.replace(",", ""), clean.replace(".", "").replace(",", ".")):
                value = _dec(form)
                if value is not None:
                    out.add(value)
    return out


def rate_was_given(rate: Any, current: Any, text: str) -> bool:
    """Whether the person wrote this rate, or a percentage that turns the current rate into it."""
    value, now = _dec(rate), _dec(current) or Decimal(0)
    if value is None:
        return False
    numbers = typed_numbers(text)
    if value in numbers:
        return True
    tolerance = max(Decimal("0.01"), abs(now) * Decimal("0.001"))
    percents = [p for p in numbers if 0 < p <= 1000]
    return now > 0 and any(
        abs(value - now * (1 + sign * p / 100)) <= tolerance for p in percents for sign in (Decimal(1), Decimal(-1))
    )


def clean_row(row: dict[str, Any], currency: str) -> dict[str, Any] | None:
    """A resource row as ``metadata.resources`` stores it, or ``None`` without a name, quantity or rate."""
    qty, rate = _dec(row.get("quantity")), _dec(row.get("unit_rate"))
    name = " ".join(str(row.get("name") or row.get("description") or "").split())[:200]
    if not name or qty is None or rate is None or qty < 0 or rate < 0:
        return None
    kind = str(row.get("type") or "material").strip().lower()
    kind = {"labour": "labor", "machine": "equipment", "machinery": "equipment"}.get(kind, kind)
    out: dict[str, Any] = {
        "name": name,
        "type": kind if kind in RESOURCE_TYPES else "other",
        "unit": str(row.get("unit") or "").strip()[:30] or "pcs",
        "quantity": round(float(qty), 6),
        "unit_rate": round(float(rate), 4),
    }
    code = str(row.get("code") or row.get("resource_code") or "").strip()[:64]
    money = str(row.get("currency") or currency or "").strip()[:10]
    if code:
        out["code"] = code
    if money:
        out["currency"] = money
    return out


def build_up(item: Any) -> list[dict[str, Any]]:
    """The item's resource rows per unit; an item without a breakdown is one row of itself."""
    currency = item.currency or ""
    raw = item.components if isinstance(item.components, list) else []
    rows = [c for c in (clean_row(r, currency) for r in raw if isinstance(r, dict)) if c is not None]
    if rows:
        return rows[:MAX_RESOURCES]
    own = {
        "name": item.description or item.code,
        "code": item.code,
        "type": getattr(item, "resource_type", None) or "other",
        "unit": item.unit,
        "quantity": 1,
        "unit_rate": rate_per_unit(item),
    }
    cleaned = clean_row(own, currency)
    return [cleaned] if cleaned is not None else []


def rate_result(item: Any, *, with_resources: bool = False) -> dict[str, Any]:
    """A row as the chat shows it and the model reads it."""
    out = {
        "id": str(item.id),
        "code": item.code,
        "description": item.description or "",
        "unit": item.unit or "",
        "rate": format(rate_per_unit(item).quantize(Decimal("0.0001")).normalize(), "f"),
        "currency": item.currency or "",
        "region": item.region or "",
        "source": item.source or "",
        "link": costs_link(item),
    }
    if with_resources:
        keys = ("name", "type", "unit", "quantity", "unit_rate")
        out["resources"] = [{k: r[k] for k in keys} for r in build_up(item)]
    return out


def rate_citation(item: Any) -> dict[str, Any]:
    """The row as a source chip under the answer."""
    quote = f"{' '.join(str(item.description or '').split())[:120]}, {rate_text(item)}"
    return {
        "kind": "rate",
        "ref": item.code,
        "quote": quote + (f", {item.region}" if item.region else ""),
        "deep_link": costs_link(item),
    }
