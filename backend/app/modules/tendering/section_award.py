# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Award a package section by section, and write each winner's prices to the bill with their source.

A trade package is often split between firms: groundworks to one, paving to
another. ``award_sections`` takes ``{section: bid}`` pairs, writes the chosen
bid's unit rates into the lines under that section and records who won what in
the package metadata (``section_awards``). Every line it prices carries its
source: ``price_basis = quotation`` and ``metadata.unit_price_source`` naming the
package, bid and firm, and the line is switched to the unit-price mode so a
resource build-up kept on it cannot re-derive the awarded rate later.

The package itself stays open. Closing it, with the contract and purchase
order the whole-package award drafts, is still ``apply-winner``; this is the
step before it, so a buyer can level, award by trade and see what is left.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import t
from app.modules.boq.models import BOQ, Position
from app.modules.boq.pricing_mode import MODE_KEY, MODE_UNIT_PRICE, PRICE_SOURCE_KEY

logger = logging.getLogger(__name__)

META_KEY = "section_awards"
SOURCE_KIND = "tender_award"
PRICE_BASIS = "quotation"

RULE_SECTION_AWARD_BID_OF_PACKAGE = "tendering.section_award.bid_of_package"
RULE_SECTION_AWARD_SECTION_IN_SCOPE = "tendering.section_award.section_in_scope"
RULE_SECTION_AWARD_BID_PRICES_SECTION = "tendering.section_award.bid_prices_section"


def check_award(entry: dict[str, Any]) -> list[dict[str, str]]:
    """Findings for one section award; ``entry`` carries what the service resolved for it.

    Keys: ``section_id``, ``section_in_package`` (a section of this package), ``bid_in_package``,
    ``section_lines`` and ``priced_lines`` (counts of lines of the section and of those the bid prices).
    """
    sid = str(entry.get("section_id") or "")
    out: list[dict[str, str]] = []
    if not entry.get("section_in_package"):
        out.append({"rule_id": RULE_SECTION_AWARD_SECTION_IN_SCOPE, "section_id": sid})
    if not entry.get("bid_in_package"):
        out.append({"rule_id": RULE_SECTION_AWARD_BID_OF_PACKAGE, "section_id": sid})
    if int(entry.get("section_lines") or 0) and not int(entry.get("priced_lines") or 0):
        out.append({"rule_id": RULE_SECTION_AWARD_BID_PRICES_SECTION, "section_id": sid})
    return out


def stamp_price_source(
    metadata: Mapping[str, Any] | None,
    *,
    package_id: uuid.UUID | str,
    bid_id: uuid.UUID | str,
    company_name: str,
    awarded_at: str,
    awarded_by: str | None = None,
    section_id: str | None = None,
) -> dict[str, Any]:
    """A copy of a position's metadata saying its unit rate is an awarded quotation."""
    out = dict(metadata or {})
    source: dict[str, Any] = {
        "kind": SOURCE_KIND,
        "package_id": str(package_id),
        "bid_id": str(bid_id),
        "company_name": company_name,
        "awarded_at": awarded_at,
    }
    if awarded_by:
        source["awarded_by"] = str(awarded_by)
    if section_id:
        source["section_id"] = str(section_id)
    out[PRICE_SOURCE_KEY] = source
    out[MODE_KEY] = MODE_UNIT_PRICE
    return out


def section_line_ids(positions: Sequence[Any], section_id: str, in_scope_ids: set[str]) -> list[str]:
    """Ids of the priceable lines under a section (any depth) that the package covers.

    An empty ``in_scope_ids`` means the package covers the whole bill.
    """
    children: dict[str | None, list[Any]] = {}
    for p in positions:
        parent = getattr(p, "parent_id", None)
        children.setdefault(str(parent) if parent else None, []).append(p)
    out: list[str] = []
    stack = [section_id]
    seen: set[str] = set()
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        for child in children.get(current, []):
            cid = str(child.id)
            if str(getattr(child, "unit", "") or "") in ("", "section"):
                stack.append(cid)
            elif not in_scope_ids or cid in in_scope_ids:
                out.append(cid)
    return out


def top_level_sections(positions: Iterable[Any]) -> list[str]:
    """Ids of the top-level section rows of a bill, the units a package is usually awarded in."""
    return [
        str(p.id)
        for p in positions
        if getattr(p, "parent_id", None) is None and str(getattr(p, "unit", "") or "") in ("", "section")
    ]


def package_sections(positions: Sequence[Any], in_scope_ids: set[str], awarded: set[str]) -> list[str]:
    """Top-level sections the package covers; one it does not cover cannot be awarded through it."""
    return [
        sid
        for sid in top_level_sections(positions)
        if not in_scope_ids or sid in awarded or section_line_ids(positions, sid, in_scope_ids)
    ]


class SectionAwardService:
    """Writes section awards to the bill and the package."""

    def __init__(self, session: AsyncSession) -> None:
        from app.modules.tendering.service import TenderingService

        self.session = session
        self.tendering = TenderingService(session)

    async def status(self, package_id: uuid.UUID) -> dict[str, Any]:
        """Which sections are awarded to whom and which are still open."""
        package = await self.tendering.get_package(package_id)
        positions = await self._positions(package)
        by_id = {str(p.id): p for p in positions}
        awards = self._awards(package)
        from app.modules.tendering.service import _scope_position_ids

        in_scope = {pid for pid in _scope_position_ids(package.metadata_) if pid in by_id}
        sections = []
        for sid in package_sections(positions, in_scope, set(awards)):
            award = awards.get(sid)
            sections.append(
                {
                    "section_id": sid,
                    "ordinal": by_id[sid].ordinal,
                    "description": by_id[sid].description,
                    "award": award,
                }
            )
        open_ids = [s["section_id"] for s in sections if s["award"] is None]
        return {
            "package_id": str(package.id),
            "sections": sections,
            "open_sections": open_ids,
            "complete": not open_ids,
        }

    async def award(
        self,
        package_id: uuid.UUID,
        pairs: Sequence[tuple[uuid.UUID, uuid.UUID]],
        *,
        awarded_by: str | None = None,
    ) -> dict[str, Any]:
        """Award each ``(section_id, bid_id)`` and write the section's lines.

        Raises:
            HTTPException 404/400: package without a bill, or a bid of another package.
            HTTPException 409: package not in an awardable state, bid disqualified, or the bill locked.
            HTTPException 422: a section that is not part of the package, or a bid in another currency.
        """
        from app.modules.tendering.service import (
            _AWARDABLE_PACKAGE_STATES,
            _NON_AWARDABLE_BID_STATES,
            _scope_position_ids,
            _to_decimal,
        )

        package = await self.tendering.get_package(package_id)
        if package.boq_id is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=t("api_errors.award_package_no_boq"))
        if package.status not in _AWARDABLE_PACKAGE_STATES:
            raise HTTPException(
                status.HTTP_409_CONFLICT, detail=t("api_errors.award_package_status", status=package.status)
            )
        if not pairs:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="no_awards")
        boq_locked = bool(
            (await self.session.execute(select(BOQ.is_locked).where(BOQ.id == package.boq_id))).scalar_one_or_none()
        )
        if boq_locked:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="boq_locked")

        positions = await self._positions(package)
        by_id = {str(p.id): p for p in positions}
        scope = _scope_position_ids(package.metadata_)
        bids = {b.id: b for b in await self.tendering.repo.list_bids_for_package(package_id)}
        project_currency = await self._project_currency(package)
        awarded_at = datetime.now(UTC).isoformat()
        meta = dict(package.metadata_ or {})
        awards: dict[str, Any] = dict(meta.get(META_KEY) or {}) if isinstance(meta.get(META_KEY), dict) else {}
        results: list[dict[str, Any]] = []

        for section_id, bid_id in pairs:
            sid = str(section_id)
            section = by_id.get(sid)
            if section is None or str(section.unit or "") not in ("", "section"):
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail={
                        "code": "section_not_in_package",
                        "rule_id": RULE_SECTION_AWARD_SECTION_IN_SCOPE,
                        "section_id": sid,
                    },
                )
            bid = bids.get(bid_id)
            if bid is None:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    detail={
                        "code": "bid_not_in_package",
                        "rule_id": RULE_SECTION_AWARD_BID_OF_PACKAGE,
                        "bid_id": str(bid_id),
                    },
                )
            if bid.status in _NON_AWARDABLE_BID_STATES:
                raise HTTPException(
                    status.HTTP_409_CONFLICT, detail=t("api_errors.award_bid_status", status=bid.status)
                )
            bid_ccy = (bid.currency or "").strip().upper()
            if project_currency and bid_ccy and bid_ccy != project_currency:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail={"code": "currency_mismatch", "project_currency": project_currency, "bid_currency": bid_ccy},
                )
            line_ids = set(section_line_ids(positions, sid, scope))
            rates = {
                str(item["position_id"]): item["unit_rate"]
                for item in (bid.line_items or [])
                if isinstance(item, dict) and item.get("position_id") and item.get("unit_rate") not in (None, "")
            }
            priced = [pid for pid in line_ids if pid in rates]
            if line_ids and not priced:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail={
                        "code": "bid_prices_nothing_in_section",
                        "rule_id": RULE_SECTION_AWARD_BID_PRICES_SECTION,
                        "section_id": sid,
                    },
                )
            amount = Decimal("0")
            for pid in priced:
                position = by_id[pid]
                rate = _to_decimal(rates[pid])
                qty = _to_decimal(position.quantity)
                from app.modules.boq.service import _quantize_money_str

                position.unit_rate = _quantize_money_str(rate)
                position.total = _quantize_money_str(qty * rate)
                position.price_basis = PRICE_BASIS
                position.metadata_ = stamp_price_source(
                    position.metadata_,
                    package_id=package_id,
                    bid_id=bid.id,
                    company_name=bid.company_name,
                    awarded_at=awarded_at,
                    awarded_by=awarded_by,
                    section_id=sid,
                )
                amount += qty * rate
            unpriced = sorted(line_ids - set(priced))
            awards[sid] = {
                "bid_id": str(bid.id),
                "company_name": bid.company_name,
                "awarded_at": awarded_at,
                "awarded_by": str(awarded_by) if awarded_by else None,
                "positions_updated": len(priced),
                "positions_unpriced": len(unpriced),
                "amount": format(amount, "f"),
            }
            results.append({"section_id": sid, **awards[sid], "unpriced_position_ids": unpriced})
        await self.session.flush()
        meta[META_KEY] = awards
        await self.tendering.repo.update_package_fields(package_id, metadata_=meta)
        package.metadata_ = meta
        state = await self.status(package_id)
        logger.info("Section awards on package %s: %d section(s) by %s", package_id, len(results), awarded_by)
        return {
            "package_id": str(package_id),
            "results": results,
            "complete": state["complete"],
            "open_sections": state["open_sections"],
        }

    # ── helpers ────────────────────────────────────────────────────────────

    @staticmethod
    def _awards(package: Any) -> dict[str, Any]:
        raw = (package.metadata_ or {}).get(META_KEY)
        return dict(raw) if isinstance(raw, dict) else {}

    async def _positions(self, package: Any) -> list[Position]:
        if package.boq_id is None:
            return []
        rows = await self.session.execute(
            select(Position).where(Position.boq_id == package.boq_id).order_by(Position.sort_order, Position.ordinal)
        )
        return list(rows.scalars().all())

    async def _project_currency(self, package: Any) -> str:
        from app.modules.projects.repository import ProjectRepository

        project = await ProjectRepository(self.session).get_by_id(package.project_id)
        return (getattr(project, "currency", "") or "").strip().upper() if project is not None else ""
