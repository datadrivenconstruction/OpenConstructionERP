"""DXF export: read the file back with a second parser and compare to the known answers."""

from __future__ import annotations

import io
import math

import ezdxf
import pytest
from ezdxf.audit import Auditor

from app.modules.takeoff.export_dxf import DxfOptions, build_dxf, layer_name
from tests.modules.takeoff._export_fixtures import PPM_1_100, area_m2, make, rect


def _read(data: bytes) -> ezdxf.document.Drawing:
    return ezdxf.read(io.StringIO(data.decode("utf-8")))


def _poly_area(poly) -> float:
    pts = [(p[0], p[1]) for p in poly.get_points("xy")]
    n = len(pts)
    return abs(sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))) / 2


def test_round_trip_areas_lengths_counts_in_metres() -> None:
    slab_pts = rect(100, 100, 360, 180)
    slab = make("area", group="Slab", points=slab_pts, value=area_m2(slab_pts), annotation="Room 1")
    wall = make("distance", group="Walls", points=[(100, 100), (460, 100)], value=360 / PPM_1_100)
    doors = make("count", group="Doors", points=[(10, 10), (20, 10), (30, 10)], value=3, count=3)
    data, rep = build_dxf([slab, wall, doors], sheet_sizes={("doc-1", 1): (842.0, 595.0)})
    doc = _read(data)
    assert not Auditor(doc).run()
    assert doc.header["$INSUNITS"] == 6 and doc.header["$MEASUREMENT"] == 1
    layers = {layer.dxf.name for layer in doc.layers}
    assert {"TK-Slab", "TK-Walls", "TK-Doors", "TK-SHEETS"} <= layers
    msp = doc.modelspace()

    areas = [e for e in msp.query("LWPOLYLINE") if e.dxf.layer == "TK-Slab"]
    assert len(areas) == 1 and areas[0].closed
    assert _poly_area(areas[0]) == pytest.approx(slab.measurement_value, rel=1e-6)  # real-world m2
    assert len(msp.query("HATCH")) == 1  # one solid fill for the one area

    walls = [e for e in msp.query("LWPOLYLINE") if e.dxf.layer == "TK-Walls"]
    assert len(walls) == 1 and not walls[0].closed
    p = [(v[0], v[1]) for v in walls[0].get_points("xy")]
    assert math.dist(p[0], p[1]) == pytest.approx(wall.measurement_value, rel=1e-6)

    assert len([c for c in msp.query("CIRCLE") if c.dxf.layer == "TK-Doors"]) == 3
    texts = [t.dxf.text for t in msp.query("TEXT")]
    assert any("Room 1" in t and "m²" in t for t in texts)
    assert any(t.startswith("A-101.pdf p.1") for t in texts)
    # id round-trips through extended data
    xd = areas[0].get_xdata("OPENCONSTRUCTION_TAKEOFF")
    assert xd[0].value == slab.id
    assert rep.drawn == 3 and rep.skipped_uncalibrated == 0


@pytest.mark.parametrize(
    ("unit", "insunits", "k"), [("mm", 4, 1000.0), ("ft", 2, 1 / 0.3048), ("in", 1, 1 / 0.0254), ("cm", 5, 100.0)]
)
def test_units_scale_coordinates_and_header(unit: str, insunits: int, k: float) -> None:
    wall = make("distance", points=[(0, 0), (PPM_1_100 * 10, 0)], value=10.0)
    data, _ = build_dxf([wall], DxfOptions(unit=unit, sheet_frames=False, labels=False), {("doc-1", 1): (842.0, 595.0)})
    doc = _read(data)
    assert doc.header["$INSUNITS"] == insunits
    line = next(iter(doc.modelspace().query("LWPOLYLINE")))
    p = [(v[0], v[1]) for v in line.get_points("xy")]
    assert math.dist(p[0], p[1]) == pytest.approx(10.0 * k, rel=1e-6)


def test_unit_rejected() -> None:
    with pytest.raises(ValueError):
        build_dxf([], DxfOptions(unit="parsec"))


def test_y_axis_is_flipped_to_cad_orientation() -> None:
    top = make("count", points=[(50, 20)], value=1, count=1)  # near the top of the sheet in viewer space
    bottom = make("count", points=[(50, 560)], value=1, count=1, group="B")
    doc = _read(
        build_dxf([top, bottom], DxfOptions(sheet_frames=False, labels=False), {("doc-1", 1): (842.0, 595.0)})[0]
    )
    ys = {c.dxf.layer: c.dxf.center.y for c in doc.modelspace().query("CIRCLE")}
    assert ys["TK-Slab"] > ys["TK-B"]


def test_two_sheets_do_not_overlap() -> None:
    a = make("area", points=rect(0, 0, 800, 500), value=1.0, page=1)
    b = make("area", points=rect(0, 0, 800, 500), value=1.0, page=2)
    doc = _read(
        build_dxf(
            [a, b], DxfOptions(labels=False, hatch=False), {("doc-1", 1): (842.0, 595.0), ("doc-1", 2): (842.0, 595.0)}
        )[0]
    )
    polys = [e for e in doc.modelspace().query("LWPOLYLINE") if e.dxf.layer == "TK-Slab"]
    xs = sorted(min(v[0] for v in e.get_points("xy")) for e in polys)
    width = 842.0 / PPM_1_100
    assert xs[1] - xs[0] > width  # second sheet starts beyond the first sheet's width


def test_uncalibrated_sheets_skipped_or_paper() -> None:
    m = make("area", points=rect(0, 0, 144, 72), value=None, ppm=None)
    _data, rep = build_dxf([m])
    assert rep.drawn == 0 and rep.skipped_uncalibrated == 1
    data, rep = build_dxf([m], DxfOptions(uncalibrated="paper", sheet_frames=True))
    doc = _read(data)
    assert rep.drawn == 1
    area = next(e for e in doc.modelspace().query("LWPOLYLINE") if e.dxf.layer == "TK-Slab")
    # 144 x 72 pt = 2 x 1 paper inches -> 2 x 1 * 0.0254^2 m2 in paper units
    assert _poly_area(area) == pytest.approx(2 * 1 * 0.0254**2, rel=1e-6)
    assert any("paper scale" in t.dxf.text for t in doc.modelspace().query("TEXT"))


def test_deductions_go_to_their_own_dashed_layer_without_hatch() -> None:
    gross = make("area", points=rect(0, 0, 400, 400), value=10.0)
    hole = make("area", points=rect(50, 50, 40, 40), value=0.1, deduction=True, group="Slab")
    doc = _read(
        build_dxf([gross, hole], DxfOptions(labels=True, sheet_frames=False), {("doc-1", 1): (842.0, 595.0)})[0]
    )
    msp = doc.modelspace()
    opening = [e for e in msp.query("LWPOLYLINE") if e.dxf.layer == "TK-Slab-OPENINGS"]
    assert len(opening) == 1 and opening[0].dxf.linetype == "DASHED"
    assert len(msp.query("HATCH")) == 1
    assert any(t.dxf.text.startswith("-") for t in msp.query("TEXT"))


def test_skips_are_reported_not_silent() -> None:
    imported = make("area", points=[], value=12.0, source="table_import", meta={"measured_outside": True})
    note = make("text", points=[(1, 1)], value=None)
    degenerate = make("area", points=[(0, 0), (1, 1)], value=0.0)
    ok = make("distance", points=[(0, 0), (10, 0)], value=1.0)
    _data, rep = build_dxf([imported, note, degenerate, ok])
    assert (rep.skipped_no_geometry, rep.skipped_annotations, rep.skipped_degenerate, rep.drawn) == (1, 1, 1, 1)


def test_layer_names_are_cad_legal() -> None:
    assert layer_name("A/B:C*D?") == "TK-A_B_C_D_"
    assert layer_name("   ") == "TK-General"
    assert len(layer_name("x" * 400)) == 255
    assert layer_name("Wände Стены 墙") == "TK-Wände Стены 墙"
    data, _ = build_dxf([make("area", group="A/B", points=rect(0, 0, 100, 100), value=1.0)])
    assert "TK-A_B" in {layer.dxf.name for layer in _read(data).layers}


def test_large_export_is_fast() -> None:
    import time

    ms = [
        make("area", group=f"G{i % 25}", points=rect(i % 60 * 10, i // 60 * 10, 8, 8), value=0.1) for i in range(5000)
    ]
    t0 = time.perf_counter()
    data, rep = build_dxf(ms, sheet_sizes={("doc-1", 1): (4000.0, 3000.0)})
    assert rep.drawn == 5000 and time.perf_counter() - t0 < 20
    assert len(_read(data).modelspace().query("LWPOLYLINE")) >= 5000
