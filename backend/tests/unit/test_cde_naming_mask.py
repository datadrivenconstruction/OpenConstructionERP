# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Document naming masks: every shipped preset parses, accepts its own example and refuses a bad name per field.

Pure tests over :mod:`app.modules.cde.naming` and the shared core engine; the
upload entry points are covered in ``tests/integration/test_cde_naming_enforcement.py``.
"""

from __future__ import annotations

import pytest

from app.modules.cde import naming as nm

#: One compliant name per preset and one that breaks a named field.
CASES: dict[str, tuple[str, str, str]] = {
    "iso19650": ("PRJ1-ABC-ZZ-01-DR-A-0001.pdf", "PRJ1-ABC-ZZ-01-XX-A-0001.pdf", "form"),
    "uk": ("PRJ1-ABC-ZZ-01-M3-S-000123.ifc", "PRJ1-ABC-ZZ-01-M3-S-123.ifc", "number"),
    "de": ("PRJ1_ARC_AR_ZZ_EG_PL_001.pdf", "PRJ1_ARC_QQ_ZZ_EG_PL_001.pdf", "discipline"),
    "fr": ("PRJ_MOE_APD_ARC_ZZ_R1_PLN_001.pdf", "PRJ_MOE_XYZ_ARC_ZZ_R1_PLN_001.pdf", "phase"),
    "us": ("A-101.pdf", "N-101.pdf", "discipline"),
    "ru": ("1234-01-КЖ1.pdf", "1234-01-ЖЖ.pdf", ""),
    "kz": ("2024.15-2-АР.dwg", "2024.15-2-ЖЖ.dwg", ""),
    "ae": ("PRJ1-ABC-ZZ-01-DR-A-0001_REV.pdf", "PRJ1-ABC-ZZ-01-QQ-A-0001.pdf", "form"),
    "custom": ("PRJ1-A-0001.pdf", "PRJ1-A-1.pdf", "number"),
}


def test_every_required_country_has_a_preset() -> None:
    ids = {p["id"] for p in nm.list_presets()}
    assert {"iso19650", "uk", "de", "fr", "us", "ru", "kz", "ae", "custom"} <= ids


@pytest.mark.parametrize("preset_id", sorted(CASES))
def test_preset_mask_is_usable(preset_id: str) -> None:
    scheme = nm.preset_scheme(preset_id)
    assert nm.scheme_errors(scheme) == []
    assert "photo" not in scheme.applies_to


@pytest.mark.parametrize("preset_id", sorted(CASES))
def test_preset_accepts_its_example_and_names_the_failing_field(preset_id: str) -> None:
    good, bad, field = CASES[preset_id]
    scheme = nm.preset_scheme(preset_id)
    ok = nm.check_name(scheme, good)
    assert ok["valid"], ok["violations"]
    assert all(p["ok"] for p in ok["parts"])
    wrong = nm.check_name(scheme, bad)
    assert not wrong["valid"]
    if field:
        assert field in {v["field"] for v in wrong["violations"]}
        assert any(p["code"] == field and not p["ok"] for p in wrong["parts"])


def test_suggestion_fixes_case_padding_codes_and_drops_status_segments() -> None:
    scheme = nm.preset_scheme("iso19650")
    assert nm.check_name(scheme, "prj1-abc-zz-01-dr-a-1.pdf")["suggestion"] == "PRJ1-ABC-ZZ-01-DR-A-0001.pdf"
    assert nm.check_name(scheme, "prj1 abc dr arch 12.PDF")["suggestion"] == "PRJ1-ABC-ZZ-XX-DR-A-0012.pdf"
    assert nm.check_name(scheme, "PRJ1-ABC-ZZ-01-DR-A-0001-S2-P01.pdf")["suggestion"] == "PRJ1-ABC-ZZ-01-DR-A-0001.pdf"
    # A name that cannot be mapped onto the fields gets no guess.
    assert nm.check_name(scheme, "IMG_1234.jpg")["suggestion"] is None


def test_status_and_revision_inside_the_name_are_refused_where_the_preset_says_so() -> None:
    scheme = nm.preset_scheme("iso19650")
    result = nm.check_name(scheme, "PRJ1-ABC-ZZ-01-DR-A-0001-S2.pdf")
    assert not result["valid"]
    assert any(v["code"] == "numbering_metadata_in_number" for v in result["violations"])


def test_cyrillic_mask_upper_cases_and_matches_glued_codes() -> None:
    scheme = nm.preset_scheme("ru")
    assert nm.check_name(scheme, "1234-01-КЖ.pdf")["valid"]
    assert nm.check_name(scheme, "1234-01-кж.pdf")["suggestion"] == "1234-01-КЖ.pdf"


def test_a_container_code_is_checked_without_an_extension() -> None:
    scheme = nm.preset_scheme("iso19650")
    assert nm.check_name(scheme, "PRJ1-ABC-ZZ-01-DR-A-0001", has_extension=False)["valid"]


def test_an_edited_mask_with_a_broken_field_is_refused() -> None:
    body = nm.preset_scheme("custom").model_dump(mode="json")
    body["fields"][0]["pattern"] = "^[A-Z"
    assert any(e.startswith("pattern_invalid") for e in nm.scheme_errors(nm.NamingScheme.model_validate(body)))
    body = nm.preset_scheme("custom").model_dump(mode="json")
    body["fields"].append(dict(body["fields"][0]))
    assert "field_duplicate" in nm.scheme_errors(nm.NamingScheme.model_validate(body))


def test_country_picks_its_preset() -> None:
    assert nm.preset_for_country("GB") == "uk"
    assert nm.preset_for_country("de") == "de"
    assert nm.preset_for_country("KZ") == "kz"
    assert nm.preset_for_country("BR") == "iso19650"
    assert nm.preset_for_country(None) == "iso19650"


def test_mask_text_shows_optional_fields_in_brackets() -> None:
    assert nm.preset_scheme("us").mask_text() == "DISCIPLINE-FORMNUMBER[_SUFFIX]"
