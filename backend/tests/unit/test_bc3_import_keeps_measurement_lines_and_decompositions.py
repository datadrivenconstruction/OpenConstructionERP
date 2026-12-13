"""A BC3 partida keeps its ~M measurement lines and its ~D components instead of dropping them."""

from __future__ import annotations

import asyncio

from app.modules.boq.importers.bc3 import BC3Importer

# Written for this test; no third-party file.
_BC3 = "\n".join(
    [
        "~V|Test|FIEBDC-3/2016|Prog|01012026|Obra|UTF-8||EUR|",
        "~C|OBRA##||Obra|0|||3|",
        "~C|C01#||Cimentacion|0|||1|",
        "~C|P1|m3|Hormigon de limpieza|50|||0|",
        "~C|MO1|h|Oficial 1a|20|||1|",
        "~C|MQ1|h|Vibrador|5|||2|",
        "~C|MT1|m3|Hormigon HM-20|40|||3|",
        "~D|OBRA##|C01#\\1\\1|",
        "~D|C01#|P1\\1\\1|",
        "~D|P1|MO1\\1\\0.5\\MQ1\\\\0.1\\MT1\\1.05\\1|",
        "~M|C01#\\P1|1|23|0\\Zapata Z1\\4\\2\\1.5\\0.5\\0\\Zapata Z2\\2\\3\\1\\0.5\\1\\Subtotal\\\\\\\\\\0\\Deduccion\\-1\\1\\1\\1\\|Hormigon|",
    ]
)


def _parse():
    return asyncio.run(BC3Importer.parse(_BC3.encode("utf-8")))


def test_measurement_lines_reach_the_measurement_sheet() -> None:
    p1 = next(p for p in _parse().positions if p.ordinal == "P1")
    sheet = p1.metadata["measurement"]
    assert sheet["source"] == "bc3"
    assert [ln["description"] for ln in sheet["lines"]] == ["Zapata Z1", "Zapata Z2", "Deduccion"]
    z1 = sheet["lines"][0]
    assert (z1["factor"], z1["variables"], z1["formula"]) == ("4", {"L": "2", "B": "1.5", "H": "0.5"}, "L * B * H")
    assert sheet["lines"][2]["sign"] == "-"
    assert p1.quantity == 23.0


def test_decomposition_becomes_resources_and_components_are_not_bill_lines() -> None:
    imported = _parse()
    p1 = next(p for p in imported.positions if p.ordinal == "P1")
    by_code = {r["code"]: r for r in p1.metadata["resources"]}
    assert by_code["MO1"]["type"] == "labor" and by_code["MO1"]["quantity"] == 0.5
    assert by_code["MQ1"]["type"] == "equipment" and by_code["MQ1"]["quantity"] == 0.1
    assert by_code["MT1"]["type"] == "material" and by_code["MT1"]["total"] == 42.0
    assert {p.ordinal for p in imported.positions} == {"C01#", "P1"}
    assert not [i for i in imported.fidelity if i.get("field") == "resources"]
