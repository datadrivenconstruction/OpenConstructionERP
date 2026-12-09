# DDC-CWICR-OE: DataDrivenConstruction / OpenConstructionERP
"""The national bases have their own v3 snapshot rows, and the position count is summed, not fixed."""

from __future__ import annotations

import asyncio

import pytest

from app.modules.costs import base_registry
from app.modules.costs import router as costs_router
from app.modules.costs.cwicr_v3_catalogue import (
    _HF_PUBLISHED,
    CWICR_V3_CATALOGUES,
    catalogue_positions,
    get_catalogue,
    total_positions,
)

_NATIONAL = sorted(fam.variants[0].region for fam in base_registry.BASE_FAMILIES[1:])


@pytest.mark.parametrize("region", _NATIONAL)
def test_every_national_base_has_its_own_downloadable_snapshot(region: str) -> None:
    row = get_catalogue(region)
    assert row is not None, f"{region} has no /setup card"
    assert row.available
    assert _HF_PUBLISHED[region][1] == region, f"{region} would restore another catalogue's snapshot"
    assert row.ddc_path.split("/")[-1].startswith(f"{region}_workitems_")


def test_total_counts_each_base_once_and_covers_every_base() -> None:
    expected = sum(fam.variants[0].positions for fam in base_registry.BASE_FAMILIES)
    assert total_positions() == expected
    assert expected > 120_000
    glob = base_registry.BASE_FAMILIES[0].variants[0].positions
    # Thirty repriced markets of one catalogue are still one catalogue.
    assert total_positions(["DE_BERLIN", "USA_USD", "FR_PARIS"]) == glob
    assert total_positions(["USA_USD", "GR_NATIONAL"]) == glob + catalogue_positions("GR_NATIONAL")[1]


def _list(monkeypatch: pytest.MonkeyPatch, collections: set[str]) -> dict:
    monkeypatch.setattr(costs_router, "_v3_qdrant_url", lambda: "http://qdrant.test:6333")
    import app.modules.costs.qdrant_snapshot_loader as loader

    monkeypatch.setattr(loader, "server_collections", lambda **_kw: sorted(collections))
    return asyncio.run(costs_router.list_v3_catalogues())


def test_catalogue_endpoint_reports_summed_positions(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.costs import cwicr_unified

    monkeypatch.setattr(cwicr_unified, "collection_layout", lambda *_a, **_k: "auto")
    # Spanish legacy collection present: the Madrid market is loaded, the Andalucia base is not.
    body = _list(monkeypatch, {"cwicr_es_v3"})
    by_region = {c["region"]: c for c in body["catalogues"]}
    assert len(by_region) == len(CWICR_V3_CATALOGUES)
    assert by_region["ES_MADRID"]["install_status"] == "loaded"
    assert by_region["ES_ANDALUCIA"]["install_status"] == "available"
    assert by_region["GR_NATIONAL"]["positions"] == catalogue_positions("GR_NATIONAL")[1]
    assert body["positions_total"] == total_positions()
    assert body["positions_loaded"] == catalogue_positions("ES_MADRID")[1]
