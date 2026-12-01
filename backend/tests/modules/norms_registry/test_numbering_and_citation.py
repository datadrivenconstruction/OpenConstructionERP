# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pure parts of the norms registry: clause numbering, the import splitter, citations, validators."""

from __future__ import annotations

from datetime import date

from app.modules.norms_registry.citation import deep_link, format_citation
from app.modules.norms_registry.numbering import (
    depth_of,
    is_clause_number,
    normalize_number,
    overall_confidence,
    parent_number,
    sort_key,
    split_text,
)
from app.modules.norms_registry.validators import (
    check_effective_dates,
    check_superseded_reference,
    check_superseded_selected,
    check_unverified_reference,
)


def test_numbers_normalise_and_sort_naturally() -> None:
    assert normalize_number(" 5.2.3. ") == "5.2.3"
    assert is_clause_number("A.1.2") and is_clause_number("10.3a")
    assert not is_clause_number("2018") and not is_clause_number("hello")
    assert sorted(["10", "2", "2.10", "2.9", "A"], key=sort_key) == ["2", "2.9", "2.10", "10", "A"]
    assert depth_of("5.2.3") == 3
    assert parent_number("5.2.3") == "5.2"
    assert parent_number("5") is None


def test_split_text_proposes_clauses_with_confidence() -> None:
    page = "\n".join(
        [
            "Contents",
            "1 Scope",
            "2 Definitions",
            "1 Scope",
            "This standard applies to concrete structures.",
            "2 Definitions",
            "For the purposes of this document the following terms apply.",
            "2.1 Concrete",
            "A mixture of cement, aggregate and water.",
            "3.5 kN/m2 is the imposed load.",
        ]
    )
    clauses = split_text([page])
    numbers = [c.number for c in clauses]
    assert numbers[:3] == ["1", "2", "2.1"]
    assert all(0.0 <= c.confidence <= 1.0 for c in clauses)
    assert "applies to concrete" in clauses[0].body
    assert clauses[2].as_dict()["parent_number"] == "2"
    # a value line is not a clause heading
    assert "3.5" not in numbers
    assert 0.0 < overall_confidence(clauses) <= 1.0


def test_citations_follow_country_conventions() -> None:
    assert format_citation(country="DE", code="DIN 276", edition="2018-12", number="4.2") == (
        "DIN 276:2018-12, Abschnitt 4.2"
    )
    assert format_citation(country="GB", code="BS 8500-1", edition="2023", number="5") == "BS 8500-1:2023, cl. 5"
    ru = format_citation(country="RU", code="СП 63.13330.2018", edition="", number="10.3")
    assert ru.startswith("СП 63.13330.2018") and "п. 10.3" in ru
    assert format_citation(country="XX", code="ABC 1", edition="", number="2") == "ABC 1, 2"
    assert deep_link("d", "c") == "/norms-registry?document=d&clause=c"


def _payload(**overrides):  # type: ignore[no-untyped-def]
    base = {
        "project": {"name": "Tower", "active": True},
        "selected_documents": [{"code": "СП 63.13330.2012", "edition": "", "status": "superseded", "successor": "X"}],
        "links": [
            {
                "citation": "СП 63.13330.2012, п. 5",
                "status": "superseded",
                "target_kind": "ncr",
                "target_id": "1",
                "verification": "to_verify",
                "successor": "X",
            }
        ],
        "documents": [
            {"code": "A", "edition": "", "effective_from": date(2020, 1, 1), "effective_to": date(2019, 1, 1)}
        ],
    }
    base.update(overrides)
    return base


def test_validators_flag_superseded_unverified_and_bad_dates() -> None:
    payload = _payload()
    assert len(check_superseded_selected(payload)) == 1
    assert len(check_superseded_reference(payload)) == 1
    assert len(check_unverified_reference(payload)) == 1
    assert len(check_effective_dates(payload)) == 1


def test_inactive_project_is_not_flagged_for_superseded_norms() -> None:
    payload = _payload(project={"name": "Old", "active": False})
    assert check_superseded_selected(payload) == []
    assert check_superseded_reference(payload) == []
