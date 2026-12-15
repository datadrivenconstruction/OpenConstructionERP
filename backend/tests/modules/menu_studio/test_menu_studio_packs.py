# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Country packs name only modules that exist, and only through the neutral fields."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app.core.partner_pack.manifest import PartnerPackManifest
from app.modules.menu_studio.validators import pack_template_unknown_modules

PACKS = Path(__file__).resolve().parents[4] / "packs"
FILLED = ("germany-de", "uk-jct", "us-costdata", "china-gbt50500")


def _load(slug: str) -> PartnerPackManifest:
    path = next((PACKS / slug / "src").glob("*/manifest.py"))
    spec = importlib.util.spec_from_file_location(f"_ms_{slug.replace('-', '_')}", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.MANIFEST


@pytest.mark.parametrize("slug", FILLED)
def test_pack_recommends_existing_modules_with_a_reason_and_standard(slug: str) -> None:
    m = _load(slug)
    assert m.menu_recommendations, slug
    modules = [r.module for r in m.menu_recommendations]
    assert pack_template_unknown_modules(modules) == []
    for r in m.menu_recommendations:
        assert r.reason_key.startswith("menu_studio.reason.")
        assert r.reason and r.standard


@pytest.mark.parametrize("slug", FILLED)
def test_pack_templates_reference_only_known_modules(slug: str) -> None:
    m = _load(slug)
    assert m.menu_templates
    for t in m.menu_templates:
        assert pack_template_unknown_modules(t.modules) == [], t.id
        assert "projects" in t.modules and "dashboards" in t.modules
        assert len(t.modules) <= 30


def test_the_new_fields_are_optional_and_public() -> None:
    m = PartnerPackManifest(slug="neutral-xx", partner_name="Neutral")
    assert m.menu_recommendations == [] and m.menu_templates == [] and m.menu_labels == {}
    public = _load("germany-de").to_public_dict()
    assert public["menu_labels"] == {"boq": {"de": "LV"}}
    assert public["menu_recommendations"][0]["module"] == "boq"


def test_a_malformed_module_key_is_refused() -> None:
    with pytest.raises(ValueError, match="module key"):
        PartnerPackManifest(
            slug="neutral-xx",
            partner_name="Neutral",
            menu_recommendations=[{"module": "Not A Key", "reason_key": "menu_studio.reason.x"}],
        )
