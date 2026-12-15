"""Trade wizard templates (R18) and drag-to-move of sections.

The data is the shipped ``boq_trade_templates.json``; a market sees a country template only
when it names that country.
"""

from __future__ import annotations

import uuid

import pytest

from app.modules.boq.section_move import move_in_order
from app.modules.boq.trade_templates import check_template, get_trade_template, list_trade_templates


def test_neutral_templates_are_offered_in_every_market() -> None:
    ids = {t.id for t in list_trade_templates()}
    assert {"trade_landscape", "trade_building_csi"} <= ids
    assert not any(t.country for t in list_trade_templates())


def test_landscape_has_the_five_trades_with_subsections() -> None:
    template = get_trade_template("trade_landscape")
    assert template is not None
    assert [s.description for s in template.sections] == [
        "Demolition",
        "Hardscape",
        "Softscape",
        "Irrigation",
        "Lighting",
    ]
    assert all(section.subsections for section in template.sections)


def test_building_template_is_one_section_per_masterformat_division() -> None:
    template = get_trade_template("trade_building_csi")
    assert template is not None
    ordinals = [s.ordinal for s in template.sections]
    assert ordinals[:4] == ["01", "02", "03", "04"]
    assert {"22", "23", "26", "31", "32", "33"} <= set(ordinals)


def test_german_templates_show_only_for_germany() -> None:
    assert get_trade_template("trade_de_din276") is None
    assert get_trade_template("trade_de_din276", "US") is None
    de = get_trade_template("trade_de_din276", "de")
    assert de is not None
    assert [s.ordinal for s in de.sections] == ["100", "200", "300", "400", "500", "600", "700"]
    assert {t.id for t in list_trade_templates("DE")} >= {"trade_de_din276", "trade_de_vob_c"}


@pytest.mark.parametrize("template", list_trade_templates("DE"), ids=lambda t: t.id)
def test_every_shipped_template_is_sound(template) -> None:
    assert check_template(template) == []


def _tree() -> tuple[list[tuple[uuid.UUID, uuid.UUID | None]], dict[str, uuid.UUID]]:
    ids = {name: uuid.uuid4() for name in ("a", "a1", "a2", "b", "b1", "c")}
    rows = [
        (ids["a"], None),
        (ids["a1"], ids["a"]),
        (ids["a2"], ids["a"]),
        (ids["b"], None),
        (ids["b1"], ids["b"]),
        (ids["c"], None),
    ]
    return rows, ids


def _names(order: list[uuid.UUID], ids: dict[str, uuid.UUID]) -> list[str]:
    back = {v: k for k, v in ids.items()}
    return [back[i] for i in order]


def test_a_section_moves_with_its_children_to_the_end() -> None:
    rows, ids = _tree()
    order = move_in_order(rows, ids["a"], None, 99)
    assert _names(order, ids) == ["b", "b1", "c", "a", "a1", "a2"]


def test_a_section_moves_to_the_top() -> None:
    rows, ids = _tree()
    order = move_in_order(rows, ids["c"], None, 0)
    assert _names(order, ids) == ["c", "a", "a1", "a2", "b", "b1"]


def test_a_subsection_moves_into_another_section_at_an_index() -> None:
    rows, ids = _tree()
    order = move_in_order(rows, ids["a2"], ids["b"], 0)
    assert _names(order, ids) == ["a", "a1", "b", "a2", "b1", "c"]


def test_a_section_cannot_move_into_itself_or_its_subtree() -> None:
    rows, ids = _tree()
    with pytest.raises(ValueError, match="invalid_parent"):
        move_in_order(rows, ids["a"], ids["a1"], 0)
    with pytest.raises(ValueError, match="invalid_parent"):
        move_in_order(rows, ids["a"], ids["a"], 0)


def test_an_unknown_row_is_refused() -> None:
    rows, _ = _tree()
    with pytest.raises(ValueError, match="unknown_position"):
        move_in_order(rows, uuid.uuid4(), None, 0)
