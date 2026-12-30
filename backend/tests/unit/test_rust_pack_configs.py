"""The data the Rust server holds as a copy of Python constants must not drift from them."""

from __future__ import annotations

import asyncio
import importlib
import json
import re
from pathlib import Path

import pytest

MODULES = Path(__file__).resolve().parents[3] / "rust" / "modules"
PACKS = sorted(path.parent.name for path in MODULES.glob("*_pack/config.json"))


def _as_answered(value: object) -> object:
    """As FastAPI writes it: a Decimal becomes a string."""
    return json.loads(json.dumps(value, default=str))


def test_the_copies_are_found() -> None:
    assert PACKS


@pytest.mark.parametrize("module", PACKS)
def test_pack_configuration_copy(module: str) -> None:
    config = importlib.import_module(f"app.modules.{module}.config").PACK_CONFIG
    copy = json.loads((MODULES / module / "config.json").read_text(encoding="utf-8"))
    assert copy == _as_answered(config), f"rust/modules/{module}/config.json differs from config.py"


def test_einvoice_profile_copy() -> None:
    from app.modules.einvoice.profiles import PROFILES

    rows = [
        {"key": key, "name": p.name, "syntax": p.syntax, "region": p.region, "label": p.label}
        for key, p in PROFILES.items()
    ]
    copy = json.loads((MODULES / "einvoice" / "profiles.json").read_text(encoding="utf-8"))
    assert copy == _as_answered(rows), "rust/modules/einvoice/profiles.json differs from profiles.py"


def test_letter_templates_copy() -> None:
    from app.core.letter_templates import all_templates
    from app.modules.tendering.letter_texts import register_tendering_letter_templates

    register_tendering_letter_templates()
    rows = [
        {
            "key": letter.key,
            "module": letter.module,
            "kind": letter.kind,
            "default_language": letter.default_language,
            "placeholders": [{"name": p.name, "sample": p.sample, "required": p.required} for p in letter.placeholders],
            "defaults": {language: text.as_dict() for language, text in letter.defaults.items()},
        }
        for letter in all_templates()
        if not letter.module.startswith("test")
    ]
    # As text, because the order of the languages is part of the answer.
    copy = json.loads((MODULES / "letter_templates" / "letters.json").read_text(encoding="utf-8"))
    assert json.dumps(copy) == json.dumps(rows), "letters.json differs from what tendering/letter_texts.py registers"


def test_einvoice_mandates_copy() -> None:
    from app.modules.einvoice_clearance.regimes import COUNTRY_REGIMES

    rows = {
        country: {
            "platform": entry.platform,
            "label": entry.label,
            "identifier_label": entry.identifier_label,
            "profile_fields": list(entry.profile_fields),
            "cancellation_window_days": entry.cancellation_window_days,
            "lifecycle": entry.lifecycle,
        }
        for country, entry in COUNTRY_REGIMES.items()
    }
    copy = json.loads((MODULES / "einvoice_clearance" / "mandates.json").read_text(encoding="utf-8"))
    assert copy == rows, "mandates.json differs from country_data/einvoice_mandates"


def test_agent_rules_catalog_copy() -> None:
    from app.modules.agent_rules.router import catalog

    # As text, because the order of the entries is part of the answer. The same for the search types.
    copy = json.loads((MODULES / "agent_rules" / "catalog.json").read_text(encoding="utf-8"))
    assert json.dumps(copy) == json.dumps(asyncio.run(catalog())), "catalog.json differs from what agent_rules answers"


def test_search_types_copy() -> None:
    from app.modules.search.router import list_search_types

    copy = json.loads((MODULES / "search" / "types.json").read_text(encoding="utf-8"))
    assert json.dumps(copy) == json.dumps(asyncio.run(list_search_types("x"))), (
        "types.json differs from the collections"
    )


def test_countries_with_lease_rules() -> None:
    from app.core.regional_packages import broker_licence_policy, regional_packages
    from app.modules.leasing.country_rules import _shipped

    countries = {country for package in regional_packages().values() for country in package.get("profiles") or {}}
    stricter = set(_shipped()) | {c for c in countries if broker_licence_policy(c).get("enabled_by_default")}
    source = (MODULES / "leasing" / "src" / "check.rs").read_text(encoding="utf-8")
    named = re.search(r"const STRICTER: \[&str; \d+\] = \[(.*?)\];", source)
    assert named is not None
    assert set(re.findall(r'"(\w+)"', named[1])) == stricter
