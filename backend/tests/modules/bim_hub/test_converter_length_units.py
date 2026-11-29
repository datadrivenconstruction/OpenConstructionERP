"""DDC converter rows carry linear quantities in millimetres; the model stores SI."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.modules.bim_hub.ifc_processor import _excel_elements_to_bim_result, normalise_converter_quantities


def _quantities(rows: list[dict], tmp_path: Path) -> list[dict]:
    result = _excel_elements_to_bim_result(rows, tmp_path)
    return [e["quantities"] for e in result["elements"]]


def test_rvt_linear_quantities_become_metres_areas_untouched(tmp_path: Path) -> None:
    rows = [
        {
            "Category": "OST_Walls",
            "Name": "W1",
            "UniqueId": "a",
            "Length": 4981.25,
            "Height": 2473.7,
            "Area": 12.3,
            "Volume": 2.5,
        },
        {"Category": "OST_Walls", "Name": "W2", "UniqueId": "b", "Length": 4981.25, "Area": 7.7},
    ]
    qs = _quantities(rows, tmp_path)
    assert qs[0]["Length"] == pytest.approx(4.98125)
    assert qs[0]["Height"] == pytest.approx(2.4737)
    assert qs[0]["Area"] == 12.3
    assert qs[0]["Volume"] == 2.5
    assert sum(q["Length"] for q in qs) == pytest.approx(9.9625)  # the demo "9,962.5 m" total


def test_dwg_area_is_square_millimetres(tmp_path: Path) -> None:
    rows = [{"ClassName": "AcDbHatch", "Layer": "HATCH", "ID": "1", "Area": 27993483.0, "Length": 1500.0}]
    q = _quantities(rows, tmp_path)[0]
    assert q["Area"] == pytest.approx(27.993483)
    assert q["Length"] == pytest.approx(1.5)


def test_normalise_is_pure_and_unknown_keys_pass() -> None:
    src = {"Length": 1000.0, "Count": 3.0, "Weight": 5.0}
    assert normalise_converter_quantities(src) == {"Length": 1.0, "Count": 3.0, "Weight": 5.0}
    assert src["Length"] == 1000.0
