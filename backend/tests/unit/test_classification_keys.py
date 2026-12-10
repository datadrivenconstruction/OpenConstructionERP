"""A code classified under a standard's own key satisfies that standard's rule.

The classification map is standard name -> code (what the standard picker
stores). Every required-code rule must read that key, whichever spelling the
data carries.
"""

from __future__ import annotations

import inspect

import pytest

from app.core.classification_keys import (
    LEGACY_KEY_ALIASES,
    classification_code,
    with_classification_code,
)
from app.core.validation import rules as rules_mod
from app.core.validation.engine import ValidationContext

# rule id -> (classification key written by the UI/importers, sample code)
REQUIRED = {
    "nrm.classification_required": ("nrm", "2.6.1"),
    "masterformat.classification_required": ("masterformat", "03 30 00"),
    "sinapi.code_required": ("sinapi", "87878"),
    "nbr.classification_required": ("nbr", "1.1"),
    "gesn.code_required": ("gesn", "06-01-001-01"),
    "gbt50500.code_required": ("gb50500", "010101001001"),
    "cpwd.code_required": ("cpwd", "2.8.1"),
    "birimfiyat.code_required": ("birimfiyat", "15.150.1001"),
    "sekisan.code_required": ("sekisan", "A-100"),
    "bc3.code_required": ("bc3", "12.05"),
}


def _rule(rule_id: str):
    for _, cls in inspect.getmembers(rules_mod, inspect.isclass):
        if getattr(cls, "rule_id", None) == rule_id and cls.__module__ == rules_mod.__name__:
            return cls()
    raise AssertionError(rule_id)


async def _passes(rule_id: str, classification: dict) -> bool:
    ctx = ValidationContext(
        data={"positions": [{"id": "p1", "ordinal": "1", "classification": classification}]},
        metadata={"locale": "en"},
    )
    results = await _rule(rule_id).validate(ctx)
    assert results
    return all(r.passed for r in results)


@pytest.mark.asyncio
@pytest.mark.parametrize("rule_id", sorted(REQUIRED))
async def test_standard_key_satisfies_required_rule(rule_id: str) -> None:
    key, code = REQUIRED[rule_id]
    assert await _passes(rule_id, {key: code})
    assert not await _passes(rule_id, {})
    assert not await _passes(rule_id, {key: "   "})


@pytest.mark.asyncio
@pytest.mark.parametrize(("canonical", "legacy"), [(c, a) for c, al in LEGACY_KEY_ALIASES.items() for a in al])
async def test_legacy_spelling_still_read(canonical: str, legacy: str) -> None:
    rule_id = next(r for r, (k, _) in REQUIRED.items() if k == canonical)
    assert await _passes(rule_id, {legacy: REQUIRED[rule_id][1]})


@pytest.mark.asyncio
async def test_bc3_valid_code_reads_standard_key() -> None:
    rule = rules_mod.BC3ValidCode()
    ctx = ValidationContext(
        data={"positions": [{"id": "p", "ordinal": "1", "classification": {"bc3": "01 02"}}]},
        metadata={"locale": "en"},
    )
    results = await rule.validate(ctx)
    assert results and not results[0].passed


def test_accessor_basics() -> None:
    assert classification_code({"classification": {"bc3": " 1 "}}, "bc3") == "1"
    assert classification_code({"bc3_code": "2"}, "bc3") == "2"
    assert classification_code({"code": "3"}, "bc3") == ""
    assert classification_code({"code": "3"}, "bc3", allow_generic=True) == "3"
    assert classification_code({"classification": None}, "din276") == ""
    assert with_classification_code({"bc3_code": "x", "a": 1}, "bc3", "y") == {"a": 1, "bc3": "y"}


@pytest.mark.asyncio
async def test_bc3_importer_writes_standard_key() -> None:
    from app.modules.boq.importers.bc3 import BC3Importer

    data = b"~V|X|FIEBDC-3/2016|x|\n~C|01#||Cap|0|\n~C|E04CM040|m2|Muro|10.5|\n"
    out = await BC3Importer.parse(data)
    classes = [p.classification for p in out.positions]
    assert classes and all("bc3" in c and "bc3_code" not in c for c in classes)
