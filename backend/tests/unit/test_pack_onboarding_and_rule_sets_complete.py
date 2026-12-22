"""Packs that declare an onboarding script ship it, and the ones that lacked rule sets name registered ones."""

from __future__ import annotations

import ast
import tomllib
from pathlib import Path

import pytest
import yaml

_PACKS = Path(__file__).resolve().parents[3] / "packs"

_ONBOARDING = (
    "belgium-be", "canada-ca", "czechia-cz", "indonesia-id", "ireland-ie", "nigeria-ng",
    "portugal-pt", "singapore-sg", "eleven-areas-framework", "retail-grocery-dach", "turkey-tr-mep",
)  # fmt: skip
_RULE_SETS = (
    "denmark-dk", "korea-kr", "netherlands-nl", "norway-no", "sweden-se", "modular-prefab", "renewables-epc",
)  # fmt: skip


def _pkg(slug: str) -> Path:
    return next((_PACKS / slug / "src").glob("openconstructionerp_*"))


def _kw(slug: str, name: str) -> object:
    tree = ast.parse((_pkg(slug) / "manifest.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == name:
            return ast.literal_eval(node.value)
    return None


@pytest.mark.parametrize("slug", _ONBOARDING)
def test_the_onboarding_script_is_declared_parses_and_ships(slug: str) -> None:
    assert _kw(slug, "onboarding_script_path") == "onboarding.yaml"
    script = yaml.safe_load((_pkg(slug) / "onboarding.yaml").read_text(encoding="utf-8"))
    assert script["locale"] and script["steps"]
    ids = [s["id"] for s in script["steps"]]
    assert len(ids) == len(set(ids)) and ids[-1] == "review"
    assert "set_tax_template" not in (_pkg(slug) / "onboarding.yaml").read_text(encoding="utf-8")
    meta = tomllib.loads((_PACKS / slug / "pyproject.toml").read_text(encoding="utf-8"))
    shipped = meta["tool"]["setuptools"]["package-data"][_pkg(slug).name]
    assert "onboarding.yaml" in shipped


@pytest.mark.parametrize("slug", _RULE_SETS)
def test_the_pack_declares_generic_rule_sets(slug: str) -> None:
    # Registration of every declared id is asserted in test_pack_conformance.
    sets = _kw(slug, "validation_rule_sets")
    assert sets and "boq_quality" in sets
