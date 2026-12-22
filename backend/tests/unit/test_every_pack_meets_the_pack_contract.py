# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Every shipped pack declares the core fields, and its country resolves in core.

A country pack has to give a project its currency, locale, unit system, VAT
rows and date/number formats without anyone configuring them by hand. The
check lives in ``scripts/pack_contract.py`` so a person can print the gaps.
"""

from __future__ import annotations

import importlib.util
import pathlib

import pytest

from app.core.regional_format import ANGLO, SPACED, format_number, style_for_country

_SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "pack_contract.py"
_spec = importlib.util.spec_from_file_location("pack_contract", _SCRIPT)
contract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(contract)

_PACKS = contract._manifest_files()


def test_the_contract_sees_every_pack() -> None:
    assert len(_PACKS) >= 50


@pytest.mark.parametrize("path", _PACKS, ids=lambda p: p.parents[2].name)
def test_pack_declares_the_core_fields(path: pathlib.Path) -> None:
    row = contract.check(contract.load(path))
    assert row["missing_required"] == [], f"{row['slug']}: {row['missing_required']}"


@pytest.mark.parametrize(
    ("country", "style", "text"),
    [("ZA", SPACED, "1 234,56"), ("SG", ANGLO, "1,234.56"), ("RO", None, "1.234,56")],
)
def test_new_pack_countries_write_their_own_numbers(country: str, style, text: str) -> None:
    got = style_for_country(country)
    assert got is not None
    if style is not None:
        assert got == style
    assert format_number(1234.56, 2, got) == text
