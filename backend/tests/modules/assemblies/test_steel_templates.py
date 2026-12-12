"""Steel-fabrication assembly pack: shape, roles, units and seeding."""

from __future__ import annotations

import pytest

from app.modules.assemblies.templates_seed import ASSEMBLY_TEMPLATES, get_seed_templates
from app.modules.assemblies.templates_seed_steel import STEEL_FABRICATION_TEMPLATES

_ROLES = {"material", "labor", "equipment", "subcontractor"}


def test_pack_is_part_of_the_seed_and_names_are_unique() -> None:
    names = [t["name"] for t in get_seed_templates()]
    assert len(names) == len(set(names))
    for t in STEEL_FABRICATION_TEMPLATES:
        assert t["name"] in names


def test_pack_covers_the_requested_cost_drivers() -> None:
    roles = {c["role"] for t in STEEL_FABRICATION_TEMPLATES for c in t["components"]}
    assert {"labor", "material", "equipment", "subcontractor"} <= roles
    units = {t["unit"] for t in STEEL_FABRICATION_TEMPLATES}
    assert {"m", "kg", "pcs", "t"} <= units  # per metre, per kg, per piece, per tonne


@pytest.mark.parametrize("tpl", STEEL_FABRICATION_TEMPLATES, ids=lambda t: t["name"])
def test_template_shape(tpl: dict) -> None:
    assert tpl["category"] == "steel"
    assert tpl["classification"]["din276"] and tpl["classification"]["masterformat"]
    for lang in ("de", "ru", "es"):
        assert tpl["name_translations"][lang]
    assert len(tpl["components"]) >= 2
    for c in tpl["components"]:
        assert c["role"] in _ROLES
        assert c["factor"] > 0
        assert c["cost_match_query"] and c["unit"] and c["description"]
