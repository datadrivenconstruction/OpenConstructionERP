# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The landscape sample project a new US user starts the guided route from (RFC 38 R32)."""

from __future__ import annotations

from app.core.demo_projects import DEMO_CATALOG, DEMO_TEMPLATES

SQ_FT = 0.3048**2


def _tpl():
    return DEMO_TEMPLATES["landscape-denver"]


def test_the_landscape_sample_is_registered_for_the_us_market() -> None:
    row = next(c for c in DEMO_CATALOG if c["demo_id"] == "landscape-denver")
    assert row["country"] == "US"
    assert _tpl().region == "US"
    assert _tpl().locale == "en-US"
    assert _tpl().currency == "USD"


def test_the_sample_driveway_is_the_375_sf_the_drawing_states() -> None:
    items = {code: (unit, qty) for _s, _t, _c, rows in _tpl().sections for code, _d, unit, qty, _r, _k in rows}
    unit, qty = items["02.010"]
    assert unit == "m2"
    assert abs(qty / SQ_FT - 375) < 0.5
    assert abs(items["32.010"][1] / SQ_FT - 375) < 0.5


def test_the_sample_covers_the_landscape_trade_sections() -> None:
    titles = " ".join(t for _s, t, _c, _r in _tpl().sections).lower()
    for word in ("demolition", "excavation", "landscaping", "lighting"):
        assert word in titles
    assert len(_tpl().tender_companies) >= 2


def test_the_sample_is_a_residential_site_phased_over_fourteen_months() -> None:
    from datetime import date

    acts = _tpl().schedule_activities
    start = min(date.fromisoformat(a[1]) for a in acts)
    end = max(date.fromisoformat(a[2]) for a in acts)
    assert (end - start).days >= 395
    assert any("375 sf" in a[0] for a in acts)
    assert _tpl().total_months == 14
    assert sum(len(s[3]) for s in _tpl().sections) >= 55
