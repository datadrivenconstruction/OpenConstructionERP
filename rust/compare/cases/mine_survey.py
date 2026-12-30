"""Cases for the mine units and survey periods of a project."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from kit import Case, World

API = "/api/v1/mine-survey/projects"
UNITS = f"{API}/{{shared}}/units"
PERIODS = f"{API}/{{shared}}/periods"
ID = "319e0000-0000-4000-8000-{:012}"

TABLES = ["oe_mine_period_entry", "oe_mine_period", "oe_mine_unit"]


async def seed(world: World) -> None:
    shared = world.projects["shared"]
    units = [("B-2", "bench", "2.7000"), ("A-1", "stope", None), ("C-3", "drive", "0.1000")]
    for at, (code, kind, density) in enumerate(units):
        await world.add(
            "oe_mine_unit", id=ID.format(at), project_id=shared, code=code, name=f"Sohle «{at}»", unit_type=kind,
            density_t_m3=Decimal(density) if density else None,
            design_ch_from_m=Decimal("1234567.125") if at == 2 else None,
            design_ch_to_m=Decimal("100.000") if at == 2 else None,
            design_area_m2=Decimal("0.001") if at == 2 else None,
        )  # fmt: skip
    for at, month in enumerate((1, 3, 2)):
        await world.add(
            "oe_mine_period", id=ID.format(10 + at), project_id=shared, label=f"2026-0{month}",
            period_start=date(2026, month, 1), period_end=date(2026, month, 28),
            band_lo_pct=Decimal("-5.00") if at else None, band_hi_pct=Decimal("5.50") if at else None,
        )  # fmt: skip
    for unit, period in ((0, 10), (0, 11), (1, 10)):
        await world.add("oe_mine_period_entry", project_id=shared, unit_id=ID.format(unit), period_id=ID.format(period),
                        details="{}")  # fmt: skip


EMPTY = [
    Case("no units", UNITS, check=lambda body: body["total"] == 0),
    Case("no periods", PERIODS, check=lambda body: body["total"] == 0),
]

CASES = [
    Case("units", UNITS, check=lambda body: [unit["entry_count"] for unit in body["items"]] == [1, 2, 0]),
    Case("units, a page", f"{UNITS}?offset=1&limit=1"),
    Case("units, past the end", f"{UNITS}?offset=9", check=lambda body: body["items"] == []),
    Case("units, too many", f"{UNITS}?limit=5001", expect=422, by="python"),
    Case("units, someone else's", f"{API}/{{foreign}}/units", expect=404),
    Case("periods", PERIODS, check=lambda body: body["total"] == 3),
    Case("periods, a page", f"{PERIODS}?offset=1&limit=1"),
    Case("periods, someone else's", f"{API}/{{foreign}}/periods", expect=404),
]
