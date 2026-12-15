# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The US pack ships pool, ADU and landscape assembly templates."""

from __future__ import annotations

from app.modules.assemblies.templates_seed import ASSEMBLY_TEMPLATES
from app.modules.us_pack.assembly_templates import get_us_templates

_ROLES = {"material", "labor", "equipment", "subcontractor"}
_IMPERIAL = {"sf", "lf", "ea", "ls"}


def test_the_three_trades_are_covered() -> None:
    by_category = {t["category"] for t in get_us_templates()}
    assert {"pool", "adu", "landscape"} <= by_category


def test_names_are_unique_and_do_not_shadow_the_core_library() -> None:
    names = [t["name"] for t in get_us_templates()]
    assert len(names) == len(set(names))
    assert not set(names) & {t["name"] for t in ASSEMBLY_TEMPLATES}


def test_every_template_is_priceable_from_a_catalogue() -> None:
    for tpl in get_us_templates():
        assert tpl["unit"] in _IMPERIAL, tpl["name"]
        assert tpl["classification"].get("masterformat"), tpl["name"]
        roles = {c["role"] for c in tpl["components"]}
        assert roles <= _ROLES, tpl["name"]
        assert "material" in roles, tpl["name"]
        for comp in tpl["components"]:
            assert comp["cost_match_query"].strip() and comp["factor"] > 0, (tpl["name"], comp)
            assert len(comp["role"]) <= 20


def test_auxiliary_flag_sits_on_materials_only() -> None:
    flagged = [c for t in get_us_templates() for c in t["components"] if c.get("material_role")]
    assert flagged and all(c["role"] == "material" and c["material_role"] == "auxiliary" for c in flagged)
