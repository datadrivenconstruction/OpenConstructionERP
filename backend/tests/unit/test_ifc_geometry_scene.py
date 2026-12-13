# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""IFC tessellation when the converter writes the table but no mesh: real shapes at real positions."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.modules.bim_hub import ifc_processor
from app.modules.bim_hub.ifc_geometry import StepModel, build_ifc_scene, length_unit_scale

# Millimetre model whose site sits 2,500 km east / 5,600 km north (map coordinates).
_IFC = """ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('ViewDefinition'),'2;1');
FILE_NAME('t.ifc','2026-01-01T00:00:00',(''),(''),'','','');
FILE_SCHEMA(('IFC4'));
ENDSEC;
DATA;
#1=IFCSIUNIT(*,.LENGTHUNIT.,.MILLI.,.METRE.);
#2=IFCUNITASSIGNMENT((#1));
#3=IFCPROJECT('0aaaaaaaaaaaaaaaaaaaaa',$,'P',$,$,$,$,$,#2);
#10=IFCCARTESIANPOINT((2500000000.,5600000000.,100000.));
#11=IFCAXIS2PLACEMENT3D(#10,$,$);
#12=IFCLOCALPLACEMENT($,#11);
#20=IFCCARTESIANPOINT((10000.,0.,0.));
#21=IFCDIRECTION((0.,0.,1.));
#22=IFCDIRECTION((0.,1.,0.));
#23=IFCAXIS2PLACEMENT3D(#20,#21,#22);
#24=IFCLOCALPLACEMENT(#12,#23);
#30=IFCCARTESIANPOINT((0.,0.,0.));
#31=IFCAXIS2PLACEMENT3D(#30,$,$);
#32=IFCAXIS2PLACEMENT2D(#33,$);
#33=IFCCARTESIANPOINT((0.,0.));
#40=IFCCARTESIANPOINT((1000.,2000.,0.));
#41=IFCAXIS2PLACEMENT3D(#40,$,$);
#42=IFCLOCALPLACEMENT(#24,#41);
#43=IFCRECTANGLEPROFILEDEF(.AREA.,$,#32,4000.,200.);
#44=IFCDIRECTION((0.,0.,1.));
#45=IFCEXTRUDEDAREASOLID(#43,#31,#44,3000.);
#46=IFCSHAPEREPRESENTATION($,'Body','SweptSolid',(#45));
#47=IFCPRODUCTDEFINITIONSHAPE($,$,(#46));
#48=IFCWALL('1wallaaaaaaaaaaaaaaaaa',$,'Wall; north',$,$,#42,#47,$,$);
#50=IFCCIRCLEPROFILEDEF(.AREA.,$,#32,6000.);
#51=IFCEXTRUDEDAREASOLID(#50,#31,#44,8000.);
#52=IFCSHAPEREPRESENTATION($,'Body','SweptSolid',(#51));
#53=IFCREPRESENTATIONMAP(#31,#52);
#54=IFCCARTESIANPOINT((20000.,0.,0.));
#55=IFCCARTESIANTRANSFORMATIONOPERATOR3D($,$,#54,$,$);
#56=IFCMAPPEDITEM(#53,#55);
#57=IFCSHAPEREPRESENTATION($,'Body','MappedRepresentation',(#56));
#58=IFCPRODUCTDEFINITIONSHAPE($,$,(#57));
#59=IFCLOCALPLACEMENT(#12,#31);
#60=IFCTANK('2tankaaaaaaaaaaaaaaaaa',$,'Digester',$,$,#59,#58,$,$);
#70=IFCCARTESIANPOINTLIST3D(((0.,0.,0.),(2000.,0.,0.),(0.,2000.,0.),(0.,0.,2000.)));
#71=IFCTRIANGULATEDFACESET(#70,$,.T.,((1,3,2),(1,2,4),(1,4,3),(2,3,4)),$);
#72=IFCSHAPEREPRESENTATION($,'Body','Tessellation',(#71));
#73=IFCPRODUCTDEFINITIONSHAPE($,$,(#72));
#74=IFCCARTESIANPOINT((0.,30000.,0.));
#75=IFCAXIS2PLACEMENT3D(#74,$,$);
#76=IFCLOCALPLACEMENT(#12,#75);
#77=IFCBUILDINGELEMENTPROXY('3tessaaaaaaaaaaaaaaaaa',$,'Dome',$,$,#76,#73,$,$);
#80=IFCCARTESIANPOINT((40000.,40000.,0.));
#81=IFCAXIS2PLACEMENT3D(#80,$,$);
#82=IFCLOCALPLACEMENT(#12,#81);
#83=IFCBUILDINGELEMENTPROXY('4noshapeaaaaaaaaaaaaaa',$,'Weighbridge',$,$,#82,$,$,$);
ENDSEC;
END-ISO-10303-21;
"""

_SITE = (2_500_000.0, 5_600_000.0, 100.0)


def _rows() -> list[dict]:
    return [
        {"ID": 48, "GlobalId": "1wallaaaaaaaaaaaaaaaaa", "Category": "IfcWall", "Name": "Wall; north"},
        {"ID": 60, "GlobalId": "2tankaaaaaaaaaaaaaaaaa", "Category": "IfcTank", "Name": "Digester"},
        {"ID": 77, "GlobalId": "3tessaaaaaaaaaaaaaaaaa", "Category": "IfcBuildingElementProxy", "Name": "Dome"},
        {"ID": 83, "GlobalId": "4noshapeaaaaaaaaaaaaaa", "Category": "IfcBuildingElementProxy", "Name": "Weighbridge"},
    ]


def _world(bb: dict, offset: tuple[float, float, float]) -> tuple[tuple[float, ...], tuple[float, ...]]:
    lo = tuple(bb[f"min_{a}"] + offset[i] for i, a in enumerate("xyz"))
    hi = tuple(bb[f"max_{a}"] + offset[i] for i, a in enumerate("xyz"))
    return lo, hi


def test_step_parser_keeps_semicolons_in_strings_and_reads_units(tmp_path: Path) -> None:
    model = StepModel(_IFC)
    assert model.type(48) == "IFCWALL"
    assert model.args(48)[2] == "Wall; north"
    assert length_unit_scale(model) == pytest.approx(0.001)


def test_scene_places_and_shapes_elements(tmp_path: Path) -> None:
    ifc = tmp_path / "plant.ifc"
    ifc.write_text(_IFC, encoding="utf-8")
    elements = [
        {"stable_id": r["GlobalId"], "mesh_ref": str(r["ID"]), "name": r["Name"], "properties": {}, "quantities": {}}
        for r in _rows()
    ]
    dae, bbox, stats = build_ifc_scene(ifc, elements, tmp_path / "out")
    assert dae is not None and dae.exists() and bbox is not None
    assert (stats.meshed, stats.boxed, stats.unmatched) == (3, 1, 0)
    # Large coordinates are shifted so float32 keeps millimetres.
    assert abs(stats.offset[0]) > 1e6 and abs(stats.offset[1]) > 1e6
    assert max(abs(v) for v in (*bbox["min"].values(), *bbox["max"].values())) < 1000
    wall, tank, dome, bridge = elements

    # Wall: storey at site+10 m, rotated 90 deg; local +1 m/+2 m; 4 m x 0.2 m x 3 m profile centred.
    lo, hi = _world(wall["bounding_box"], stats.offset)
    sx, sy, sz = _SITE
    assert lo == pytest.approx((sx + 10 - 2 - 0.1, sy + 1 - 2, sz), abs=1e-3)
    assert hi == pytest.approx((sx + 10 - 2 + 0.1, sy + 1 + 2, sz + 3), abs=1e-3)
    assert wall["properties"]["geometry_source"] == "mesh"

    # Tank: mapped circle radius 6 m, 8 m tall, mapped 20 m east of the site origin.
    lo, hi = _world(tank["bounding_box"], stats.offset)
    assert lo == pytest.approx((sx + 14, sy - 6, sz), abs=0.05)
    assert hi == pytest.approx((sx + 26, sy + 6, sz + 8), abs=0.05)

    # Triangulated face set 30 m north.
    lo, hi = _world(dome["bounding_box"], stats.offset)
    assert lo == pytest.approx((sx, sy + 30, sz), abs=1e-3)
    assert hi == pytest.approx((sx + 2, sy + 32, sz + 2), abs=1e-3)

    # No shape: a box at the element's own placement, not on a grid.
    lo, hi = _world(bridge["bounding_box"], stats.offset)
    assert (lo[0] + hi[0]) / 2 == pytest.approx(sx + 40, abs=1e-3)
    assert (lo[1] + hi[1]) / 2 == pytest.approx(sy + 40, abs=1e-3)
    assert bridge["properties"]["geometry_source"] == "placement"


def test_converter_without_mesh_gets_real_geometry(tmp_path: Path) -> None:
    ifc = tmp_path / "plant.ifc"
    ifc.write_text(_IFC, encoding="utf-8")
    result = ifc_processor._excel_elements_to_bim_result(
        _rows(), tmp_path / "work", real_glb_path=None, geometry_supported=True, ifc_source=ifc
    )
    assert result["element_count"] == 4
    assert result["geometry_quality"] == "real"
    assert result["geometry_path"]
    by_ref = {e["mesh_ref"]: e for e in result["elements"]}
    assert set(by_ref) == {"48", "60", "77", "83"}
    assert not any(e.get("is_placeholder") for e in result["elements"])
    centres_x = sorted((e["bounding_box"]["min_x"] + e["bounding_box"]["max_x"]) / 2 for e in result["elements"])
    # Spread as in the file (8 m .. 40 m apart), not a row of 2.5 m grid slots.
    assert centres_x[-1] - centres_x[0] > 30
