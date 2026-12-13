# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""German state (Bundesland) procurement profiles: present, inherit the federal level, carry no invented value."""

from __future__ import annotations

from datetime import date

from app.modules.procurement_concept import profile as pr

# ISO 3166-2:DE subdivision codes of the 16 Bundeslaender.
STATES = {
    f"DE-{c}" for c in ["BW", "BY", "BE", "BB", "HB", "HH", "HE", "MV", "NI", "NW", "RP", "SL", "SN", "ST", "SH", "TH"]
}


def test_all_16_states_ship_and_pass_the_gate() -> None:
    profiles = pr.load_shipped()
    assert len(STATES) == 16
    assert set(profiles) >= STATES
    assert pr.validate_profiles(profiles) == []
    for code in STATES:
        h = profiles[code].header
        assert h.parent == "DE"
        assert h.needs_legal_review is True
        # No legal value without a source: state levels stay empty until a reviewer fills them.
        assert pr.entries(profiles[code]) == []
        assert pr.chain_of(code, profiles) == ["EU", "DE", code]


def test_state_inherits_federal_values_unconfirmed() -> None:
    profiles = pr.load_shipped()
    fed = pr.resolve("DE", profiles, date(2026, 6, 1))
    by = pr.resolve("DE-BY", profiles, date(2026, 6, 1))
    assert by.values.keys() == fed.values.keys() and fed.values
    assert all(v.origin in ("EU", "DE") and v.status == pr.STATUS_UNCONFIRMED for v in by.values.values())


def test_review_gaps_list_what_a_lawyer_must_fill() -> None:
    profiles = pr.load_shipped()
    assert pr.review_gaps("DE-HE", profiles) == list(pr.REVIEW_FAMILIES)
    assert pr.review_gaps("DE", profiles) == []


def test_non_german_profile_resolves_without_state_levels() -> None:
    profiles = pr.load_shipped()
    gb = pr.resolve("GB", profiles, date(2026, 6, 1))
    assert gb.jurisdiction == "GB" and gb.chain[-1] == "GB"
    assert not profiles["GB"].header.needs_legal_review
    assert pr.review_gaps("GB", profiles) == []
