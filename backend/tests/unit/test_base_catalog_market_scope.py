# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The cost-base catalog can be limited to the company's markets."""

from app.modules.costs import base_registry as br


def _flags(cat: dict) -> set[str]:
    return {v["flag"].upper() for f in cat["families"] for v in f["variants"] if v["flag"]}


def test_unscoped_catalog_lists_every_market() -> None:
    cat = br.public_catalog()
    assert cat["scoped_to_markets"] is False
    assert {"US", "DE"} <= _flags(cat)


def test_scoped_catalog_hides_other_countries() -> None:
    cat = br.public_catalog(markets=["US"])
    assert cat["scoped_to_markets"] is True
    assert "DE" not in _flags(cat)
    assert "US" in _flags(cat)
    assert cat["total_bases"] < br.public_catalog()["total_bases"]


def test_all_markets_wildcard_hides_nothing() -> None:
    assert br.public_catalog(markets=["*"])["total_bases"] == br.public_catalog()["total_bases"]


def test_a_loaded_base_stays_visible() -> None:
    de = next(v for v in br.iter_variants() if v.flag.upper() == "DE")
    cat = br.public_catalog(loaded_counts={de.base_region: 500}, markets=["US"])
    assert "DE" in _flags(cat)
