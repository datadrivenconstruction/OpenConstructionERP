# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Portfolio CPI/SPI/TCPI convert every project into one currency before dividing.

Summing yen and euro amounts and then dividing weighted the index by the yen's
face value: a 100 m JPY project at CPI 0.5 swamped a 1 m EUR project at CPI 1.0.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from app.modules.bi_dashboards import kpis

D = Decimal


def _project(code: str, fx: dict[str, str], *, bac: str, pv: str, ev: str, ac: str) -> tuple[str, dict, Any]:
    return (code, fx, kpis.EVMSnapshot(bac=D(bac), pv=D(pv), ev=D(ev), ac=D(ac), currency=code))


def _portfolio(*projects: tuple[str, dict, Any]) -> Any:
    snap = kpis.EVMSnapshot(is_portfolio=True)
    for code, _fx, per in projects:
        for name in ("bac", "pv", "ev", "ac"):
            setattr(snap, name, getattr(snap, name) + getattr(per, name))
            bucket = getattr(snap, f"{name}_by_currency")
            bucket[code] = bucket.get(code, D("0")) + getattr(per, name)
    snap.per_project = list(projects)
    return snap


@pytest.mark.asyncio
async def test_portfolio_cpi_is_computed_in_one_reporting_currency(monkeypatch: pytest.MonkeyPatch) -> None:
    # JPY project: 1 EUR = 160 JPY, so 160 m JPY BAC = 1 m EUR; CPI 0.5.
    jpy = _project("JPY", {"EUR": "160"}, bac="160000000", pv="80000000", ev="16000000", ac="32000000")
    # EUR project at CPI 1.0; its FX table prices a yen at 0.00625 EUR.
    eur = _project("EUR", {"JPY": "0.00625"}, bac="1000000", pv="500000", ev="300000", ac="300000")
    snap = _portfolio(jpy, eur)

    async def _snap(*_a: Any, **_k: Any) -> Any:
        return snap

    monkeypatch.setattr(kpis, "_evm_snapshot", _snap)

    result = await kpis.cpi_kpi(None, project_id=None)  # type: ignore[arg-type]

    # Reporting currency is JPY (dominant BAC bucket); EUR converts at 160.
    # EV = 16 m + 48 m = 64 m, AC = 32 m + 48 m = 80 m -> CPI 0.8.
    assert result.breakdown["reporting_currency"] == "JPY"
    assert result.value == D("0.8")
    # The blended face-value sum would have given (16 m + 0.3 m) / (32 m + 0.3 m).
    assert result.value != D("16300000") / D("32300000")


@pytest.mark.asyncio
async def test_a_project_without_a_rate_is_listed_not_blended(monkeypatch: pytest.MonkeyPatch) -> None:
    eur = _project("EUR", {}, bac="1000000", pv="500000", ev="400000", ac="500000")
    usd = _project("USD", {}, bac="10000", pv="5000", ev="5000", ac="1000")
    snap = _portfolio(eur, usd)

    async def _snap(*_a: Any, **_k: Any) -> Any:
        return snap

    monkeypatch.setattr(kpis, "_evm_snapshot", _snap)

    spi = await kpis.spi_kpi(None, project_id=None)  # type: ignore[arg-type]
    tcpi = await kpis.tcpi_kpi(None, project_id=None)  # type: ignore[arg-type]

    assert spi.breakdown["unconverted_currencies"] == ["USD"]
    assert spi.value == D("0.8")  # EUR only: 400000 / 500000
    assert tcpi.value == D("1.2")  # (1000000 - 400000) / (1000000 - 500000)
