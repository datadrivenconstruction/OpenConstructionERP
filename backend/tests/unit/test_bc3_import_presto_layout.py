"""A Presto 8.8 BC3 keeps its chapter tree, its quantities, resource classes, % lines and ~K settings."""

from __future__ import annotations

import asyncio
import uuid

from app.modules.boq.importers.bc3 import BC3Importer
from app.modules.boq.router import _resolve_import_parent


def _g(ltype="", comment="", n="", length="", width="", height="") -> str:
    return "\\".join([ltype, comment, n, length, width, height]) + "\\"


# Written for this test; no third-party file. Layout as Presto writes it: TYPE is ~C field 5,
# a chapter is referenced from ~D without its '#', ~K carries decimals and currency.
_BC3 = "\n".join(
    [
        "~V|SOFT S.A.|FIEBDC-3/2002|Presto 8.8||ANSI|",
        "~K|\\2\\3\\3\\2\\3\\3\\2\\EUR\\|0|",
        "~C|OBRA##||Edificio Ni\xf1o|1000|010126|0|",
        "~C|01#||ESTRUCTURA|0|010126|0|",
        "~C|01.01#||CIMENTACI\xd3N|0|010126|0|",
        "~C|02#||ALBA\xd1ILER\xcdA|0|010126|0|",
        "~C|P1|m3|Hormig\xf3n de limpieza|50|010126|0|",
        "~C|P2|m2|Tabique|10|010126|0|",
        "~C|P3|m|Sin medici\xf3n|4|010126|0|",
        "~C|RDND|Ud|Ajustes de redondeo|1|010126|3|",
        "~C|MO1|h|Oficial 1a|20|010126|1|",
        "~C|MQ1|h|Vibrador|5|010126|2|",
        "~C|MT1|m3|Hormigon HM-20|40|010126|3|",
        "~C|%0300|%|Medios auxiliares|0|010126|0|",
        "~C|%CS.IN|%|Costes indirectos|0|010126|0|",
        "~D|OBRA##|01\\1\\1\\02\\1\\1\\|",
        "~D|01#|01.01\\1\\1\\P2\\1\\5\\RDND\\1\\0.1\\%CS.IN\\1\\0\\|",
        "~D|01.01#|P1\\1\\23\\P3\\1\\7\\|",
        "~D|02#|P2\\1\\8\\RDND\\1\\0.2\\|",
        "~D|P1|MO1\\1\\0.5\\MQ1\\1\\0.1\\MT1\\1\\1.05\\%0300\\1\\3\\|",
        "~T|01#|Texto largo del cap\xedtulo estructura|",
        "~M|01.01#\\P1|1\\1\\|14.01|"
        + _g(comment="Zapata Z1", n="4", length="2", width="1.5", height="0.5")
        + _g(comment="Zapata Z2", n="2", length="3", width="1", height="0.5")
        + _g(ltype="1")
        + _g(comment="Hueco", n="-1", length="1", width="1", height="1")
        + _g(n="1", length="6.005")
        + "|",
        "~M|01#\\P2|1\\2\\|5|" + _g(comment="Ladrillo") + _g(ltype="1", n="1", length="2", width="2.5") + "|",
        "~M|02#\\P2|1\\1\\|9|" + _g(n="4", length="2") + "|",
    ]
)


def _parse():
    return asyncio.run(BC3Importer.parse(_BC3.encode("cp1252")))


def _by_ordinal(result):
    found: dict = {}
    for p in result.positions:
        found.setdefault(p.ordinal, p)
    return found


def test_chapters_nest_in_tree_order_and_the_root_is_the_budget_not_a_chapter() -> None:
    imported = _parse()
    rows = [
        (p.ordinal, p.metadata.get("import_parent_section", p.metadata.get("import_section")))
        for p in imported.positions
    ]
    assert rows[:5] == [("01#", ""), ("01.01#", "01#"), ("P1", "01.01#"), ("P3", "01.01#"), ("P2", "01#")]
    assert ("OBRA##", "") not in rows
    assert imported.metadata["bc3_root_name"] == "Edificio Ni\xf1o"
    assert imported.document_order is True


def test_the_same_partida_under_two_chapters_keeps_each_quantity() -> None:
    imported = _parse()
    p2 = [p for p in imported.positions if p.ordinal == "P2"]
    assert [(p.metadata["import_section"], p.quantity) for p in p2] == [("01#", 5.0), ("02#", 9.0)]
    rdnd = [p for p in imported.positions if p.ordinal == "RDND"]
    assert [p.quantity for p in rdnd] == [0.1, 0.2]


def test_quantity_comes_from_the_decomposition_when_there_is_no_measurement() -> None:
    p3 = _by_ordinal(_parse())["P3"]
    assert p3.quantity == 7.0 and p3.description == "Sin medici\xf3n"


def test_percentage_lines_on_a_chapter_are_not_bill_rows() -> None:
    imported = _parse()
    assert not [p for p in imported.positions if p.ordinal.startswith("%")]
    assert any(i.get("field") == "percentage" for i in imported.fidelity)


def test_percentage_component_is_a_share_of_the_components_before_it() -> None:
    resources = {r["code"]: r for r in _by_ordinal(_parse())["P1"].metadata["resources"]}
    assert resources["MO1"]["type"] == "labor"
    assert resources["MQ1"]["type"] == "equipment"
    assert resources["MT1"]["type"] == "material"
    base = 0.5 * 20 + 0.1 * 5 + 1.05 * 40
    assert resources["%0300"]["unit"] == "%"
    assert abs(resources["%0300"]["total"] - base * 3 / 100) < 1e-6


def test_k_record_gives_currency_and_the_decimals_a_measurement_line_is_rounded_to() -> None:
    imported = _parse()
    assert imported.currency == "EUR"
    assert _by_ordinal(imported)["P1"].metadata["measurement"]["row_decimals"] == 2


def test_chapter_extended_text_and_spanish_letters_survive() -> None:
    by = _by_ordinal(_parse())
    assert by["01#"].metadata["bc3_extended_text"].endswith("cap\xedtulo estructura")
    assert by["02#"].description == "ALBA\xd1ILER\xcdA"


def test_heading_lines_count_for_nothing_and_dimensioned_subtotal_lines_count() -> None:
    sheet = _by_ordinal(_parse())["P2"].metadata["measurement"]
    heading = next(ln for ln in sheet["lines"] if ln["description"] == "Ladrillo")
    assert heading["factor"] == "0" and heading["formula"] == "1"
    assert len(sheet["lines"]) == 2  # the heading and the type 1 line that carries dimensions


def test_measurement_sheet_is_rounded_per_line_and_flags_a_total_that_differs() -> None:
    imported = _parse()
    p1 = _by_ordinal(imported)["P1"]
    assert p1.quantity == 14.01
    assert [ln["description"] for ln in p1.metadata["measurement"]["lines"]][:2] == ["Zapata Z1", "Zapata Z2"]
    warned = [i for i in imported.fidelity if i["kind"] == "parser_warning" and i.get("position_ref")]
    assert [i["position_ref"] for i in warned] == ["P2"]


def test_expression_line_multiplies_the_dimensions() -> None:
    from app.modules.boq.importers.bc3 import _line_value, _measurement_lines

    lines = _measurement_lines("3\\1.1\\1\\1.35\\1.35\\0.2\\")
    assert abs(_line_value(lines[0], 2) - 0.40) < 1e-9
    lines = _measurement_lines("3\\a*b\\2\\3\\\\\\")
    assert _line_value(lines[0], 2) == 6.0


def test_subtotal_without_dimensions_is_left_out_and_with_dimensions_is_a_line() -> None:
    from app.modules.boq.importers.bc3 import _line_value, _measurement_lines

    assert _measurement_lines("1\\\\\\\\\\\\") == []
    lines = _measurement_lines("\\\\1\\2\\3\\\\1\\\\1\\0.5\\0.5\\\\")
    assert [round(_line_value(ln), 4) for ln in lines] == [6.0, 0.25]


def test_a_section_names_its_parent_for_the_router() -> None:
    ids = {"01#": uuid.uuid4()}
    row = {"is_section": True, "ordinal": "01.01#", "metadata": {"import_parent_section": "01#"}}
    assert _resolve_import_parent(row, ids, None) == ids["01#"]
    top = {"is_section": True, "ordinal": "02#", "metadata": {"import_parent_section": ""}}
    assert _resolve_import_parent(top, ids, ids["01#"]) is None


def test_line_with_dimensions_and_empty_units_is_a_reference_line() -> None:
    from app.modules.boq.importers.bc3 import _line_value, _measurement_lines, _sheet_total

    lines = _measurement_lines("\\Ref\\\\2\\3\\\\\\Real\\2\\1\\1\\\\\\Zero\\0\\5\\5\\")
    assert [ln.get("reference", False) for ln in lines] == [True, False, False]
    assert lines[0]["variables"] == {"L": "2", "B": "3"}
    assert _line_value(lines[0]) == 0.0
    assert _sheet_total(lines, None) == 2.0
