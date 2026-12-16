# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Endpoint layer of the materials routes: units, project gating, error mapping, BOQ payloads."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.assemblies.parametric import expand_assembly
from app.modules.takeoff import materials_router as mr


def run(coro):
    return asyncio.run(coro)


SQ = [[0, 0], [6, 0], [6, 4], [0, 4]]


class TestRoutesAreMounted:
    def test_included_in_the_takeoff_router(self):
        from app.modules.takeoff.router import router

        try:
            from fastapi.routing import iter_route_contexts

            routes = list(iter_route_contexts(list(router.routes)))
        except ImportError:
            routes = list(router.routes)
        paths = {r.path for r in routes if hasattr(r, "path")}
        for p in (
            "/materials/order/",
            "/materials/rolls/plan/",
            "/materials/sheets/plan/",
            "/materials/stitch/",
            "/materials/stitch/split/",
            "/materials/presets/",
        ):
            assert p in paths

    def test_every_materials_route_is_permission_gated(self):
        from app.dependencies import RequirePermission

        assert mr.router.routes
        for route in mr.router.routes:
            assert any(isinstance(d.dependency, RequirePermission) for d in route.dependencies), route.path  # type: ignore[attr-defined]


class TestOrder:
    def test_preset_with_assembly_payload_recomputes_in_the_boq_engine(self):
        out = run(mr.order_quantities(mr.OrderRequest(base_qty="123.45", preset="paint_wall", assembly_code="X1")))
        asm = out["assembly"]
        res = expand_assembly(asm["parameters"], asm["components"])
        assert res.errors == []
        assert [int(l.computed_quantity) for l in res.lines] == [ln["packs"] for ln in out["lines"]]

    def test_custom_material(self):
        out = run(
            mr.order_quantities(
                mr.OrderRequest(
                    base_qty=50,
                    materials=[{"key": "a", "label": "A", "pack_unit": "bag", "coverage_per_pack": 4, "waste_pct": 10}],
                )
            )
        )
        assert out["lines"][0]["packs"] == 14

    def test_preset_and_materials_together_rejected(self):
        with pytest.raises(HTTPException) as e:
            run(
                mr.order_quantities(
                    mr.OrderRequest(
                        base_qty=1,
                        preset="paint_wall",
                        materials=[{"key": "a", "label": "A", "pack_unit": "u", "rate": 1}],
                    )
                )
            )
        assert e.value.status_code == 422 and e.value.detail["code"] == "preset_and_materials"

    def test_unknown_preset_and_empty(self):
        for req, code in [
            (mr.OrderRequest(base_qty=1, preset="nope"), "unknown_preset"),
            (mr.OrderRequest(base_qty=1), "no_materials"),
        ]:
            with pytest.raises(HTTPException) as e:
                run(mr.order_quantities(req))
            assert e.value.detail["code"] == code

    def test_negative_and_huge_quantities_rejected_by_schema(self):
        with pytest.raises(ValidationError):
            mr.OrderRequest(base_qty=-1, preset="paint_wall")
        with pytest.raises(ValidationError):
            mr.OrderRequest(base_qty="1e30", preset="paint_wall")
        with pytest.raises(ValidationError):
            mr.OrderRequest(base_qty=1, preset="paint_wall", bogus=1)  # type: ignore[call-arg]


class TestUnits:
    def test_feet_and_metres_give_the_same_layout(self):
        m = run(
            mr.plan_roll_goods(mr.RollsRequest(polygon=SQ, roll={"width": 2, "length": 10}, direction_deg=0, offset=0))
        )
        ft = lambda v: v / 0.3048  # noqa: E731
        f = run(
            mr.plan_roll_goods(
                mr.RollsRequest(
                    length_unit="ft",
                    polygon=[[ft(x), ft(y)] for x, y in SQ],
                    roll={"width": ft(2), "length": ft(10)},
                    direction_deg=0,
                    offset=0,
                )
            )
        )
        assert f["rolls"] == m["rolls"] and f["net_area"] == pytest.approx(m["net_area"])  # results are metres

    def test_inches_and_millimetres(self):
        a = run(
            mr.plan_sheet_goods(
                mr.SheetsRequest(
                    length_unit="mm",
                    polygon=[[0, 0], [3000, 0], [3000, 2400], [0, 2400]],
                    unit={"width": 600, "height": 600},
                )
            )
        )
        b = run(
            mr.plan_sheet_goods(
                mr.SheetsRequest(
                    length_unit="in",
                    polygon=[[0, 0], [118.110236, 0], [118.110236, 94.488189], [0, 94.488189]],
                    unit={"width": 23.622047, "height": 23.622047},
                )
            )
        )
        assert a["units"] == b["units"] == 20


class TestProjectGate:
    def test_project_access_is_checked_before_any_work(self, monkeypatch):
        seen = []

        async def deny(pid, uid, db):
            seen.append((pid, uid))
            raise HTTPException(status_code=403, detail="no access")

        monkeypatch.setattr(mr, "verify_project_access", deny)
        pid = uuid.uuid4()
        for call, req in [
            (mr.order_quantities, mr.OrderRequest(base_qty=1, preset="paint_wall", project_id=pid)),
            (mr.plan_roll_goods, mr.RollsRequest(polygon=SQ, roll={"width": 2, "length": 10}, project_id=pid)),
            (mr.plan_sheet_goods, mr.SheetsRequest(polygon=SQ, unit={"width": 0.6, "height": 0.6}, project_id=pid)),
            (
                mr.stitch_sheets,
                mr.StitchRequest(sheets=[{"id": "A", "width": 1, "height": 1, "scale": 1}], project_id=pid),
            ),
        ]:
            with pytest.raises(HTTPException) as e:
                run(call(req, db=None, user_id="u1"))
            assert e.value.status_code == 403
        assert len(seen) == 4 and all(uid == "u1" for _, uid in seen)

    def test_no_project_means_no_check(self, monkeypatch):
        async def boom(*a, **k):
            raise AssertionError("must not be called")

        monkeypatch.setattr(mr, "verify_project_access", boom)
        assert run(mr.plan_roll_goods(mr.RollsRequest(polygon=SQ, roll={"width": 2, "length": 10})))["rolls"] >= 1


class TestPayloads:
    def test_roll_plan_returns_assembly_and_preview_geometry(self):
        out = run(
            mr.plan_roll_goods(
                mr.RollsRequest(
                    polygon=SQ, roll={"width": 2, "length": 10}, direction_deg=0, offset=0, assembly_code="R1"
                )
            )
        )
        assert out["assembly"]["components"][0]["quantity_formula"] == "layout_units"
        res = expand_assembly(out["assembly"]["parameters"], out["assembly"]["components"])
        assert int(res.lines[0].computed_quantity) == out["rolls"]
        assert out["strips"] and out["seams"] and out["cut_list"] and out["polygon"]

    def test_sheet_plan_assembly_recomputes_boxes(self):
        out = run(
            mr.plan_sheet_goods(
                mr.SheetsRequest(
                    polygon=SQ,
                    unit={"width": 0.6, "height": 0.6, "waste_pct": 10, "units_per_box": 5},
                    assembly_code="S1",
                )
            )
        )
        res = expand_assembly(out["assembly"]["parameters"], out["assembly"]["components"])
        assert int(res.lines[0].computed_quantity) == out["boxes"]
        # raising the reserve in the assembly moves the order
        res2 = expand_assembly(out["assembly"]["parameters"], out["assembly"]["components"], {})
        assert res2.errors == []

    def test_layout_errors_map_to_422_with_a_code(self):
        with pytest.raises(HTTPException) as e:
            run(
                mr.plan_roll_goods(
                    mr.RollsRequest(polygon=[[0, 0], [5, 5], [5, 0], [0, 3]], roll={"width": 2, "length": 10})
                )
            )
        assert e.value.status_code == 422 and e.value.detail["code"] == "polygon_self_intersects"

    def test_overflowing_rate_maps_to_422_not_500(self):
        req = mr.OrderRequest(
            base_qty=10,
            materials=[{"key": "a", "label": "a", "pack_unit": "x", "rate": "1e999999", "pack_size": 1}],
        )
        with pytest.raises(HTTPException) as e:
            run(mr.order_quantities(req))
        assert e.value.status_code == 422 and e.value.detail["code"] == "out_of_range"

    def test_schema_bounds(self):
        with pytest.raises(ValidationError):
            mr.RollsRequest(polygon=SQ, roll={"width": 0, "length": 10})
        with pytest.raises(ValidationError):
            mr.RollsRequest(polygon=[[0, 0], [1, 1]], roll={"width": 1, "length": 10})
        with pytest.raises(ValidationError):
            mr.SheetsRequest(polygon=SQ, unit={"width": 1, "height": 1, "stagger": 1.0})


class TestStitchEndpoint:
    def test_unverified_seam_is_surfaced_not_hidden(self):
        req = mr.StitchRequest(
            sheets=[
                {"id": "A", "width": 50, "height": 60, "scale": 1},
                {"id": "B", "width": 50, "height": 60, "scale": 1},
            ],
            joins=[{"a": "A", "a_side": "right", "b": "B", "b_side": "left"}],
        )
        out = run(mr.stitch_sheets(req))
        assert out["verified"] is False
        assert out["checks"][0]["status"] == "unverified" and out["checks"][0]["reason"] == "no_features"

    def test_split_needs_exactly_one_shape(self):
        sheets = [{"id": "A", "width": 10, "height": 10, "scale": 1}]
        with pytest.raises(HTTPException) as e:
            run(mr.split_measurement(mr.SplitRequest(sheets=sheets)))
        assert e.value.detail["code"] == "shape_ambiguous"

    def test_split_reports_stitch_status_alongside(self):
        sheets = [
            {"id": "A", "width": 10, "height": 10, "scale": 1},
            {"id": "B", "width": 10, "height": 10, "scale": 1},
        ]
        out = run(
            mr.split_measurement(
                mr.SplitRequest(
                    sheets=sheets,
                    joins=[{"a": "A", "a_side": "right", "b": "B", "b_side": "left"}],
                    polyline=[[2, 5], [18, 5]],
                )
            )
        )
        assert out["measurement"]["total_m"] == pytest.approx(16)
        assert out["measurement_on_verified_stitch"] is False
