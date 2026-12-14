"""Landscape and pool assembly pack: shape, roles, units and uniqueness in the seed."""

from __future__ import annotations

import pytest

from app.modules.assemblies.templates_seed import get_seed_templates
from app.modules.assemblies.templates_seed_landscape import LANDSCAPE_POOL_TEMPLATES

_ROLES = {"material", "labor", "equipment", "subcontractor"}


def test_pack_is_in_the_seed_with_unique_names() -> None:
    names = [t["name"] for t in get_seed_templates()]
    assert len(names) == len(set(names))
    assert all(t["name"] in names for t in LANDSCAPE_POOL_TEMPLATES)


def test_pack_covers_landscape_and_pool_trades() -> None:
    categories = {t["category"] for t in LANDSCAPE_POOL_TEMPLATES}
    assert categories == {"landscape", "pool"}
    tags = {x for t in LANDSCAPE_POOL_TEMPLATES for x in t["tags"]}
    assert {"lawn", "paver", "irrigation", "gunite", "equipment"} <= tags


@pytest.mark.parametrize("tpl", LANDSCAPE_POOL_TEMPLATES, ids=lambda t: t["name"])
def test_template_shape(tpl: dict) -> None:
    assert tpl["classification"]["din276"] and tpl["classification"]["masterformat"]
    for lang in ("de", "ru", "es"):
        assert tpl["name_translations"][lang]
    assert len(tpl["components"]) >= 3
    for c in tpl["components"]:
        assert c["role"] in _ROLES
        assert c["factor"] > 0
        assert c["cost_match_query"] and c["unit"] and c["description"]


def test_concrete_driveway_is_seeded_with_every_part_of_a_self_performed_pour() -> None:
    driveway = next(t for t in LANDSCAPE_POOL_TEMPLATES if t["name"].startswith("Concrete driveway"))
    by_query = {c["cost_match_query"]: c for c in driveway["components"]}
    text = " ".join(by_query)
    for part in ("rock base", "concrete", "reinforcing", "forms"):
        assert part in text
    roles = {c["role"] for c in driveway["components"]}
    assert {"material", "labor", "equipment"} <= roles
    assert driveway["unit"] == "m2" and "driveway" in driveway["tags"]
