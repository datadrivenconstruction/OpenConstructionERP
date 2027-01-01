"""Reality-capture scans: the register of a project and one scan."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import Case, World

TABLES = ["oe_pointcloud_scan_registration", "oe_pointcloud_scan_dataset"]
SCANS = "/api/v1/pointcloud/scans?project_id={shared}"
ONE = "/api/v1/pointcloud/scans/"
DEVIATION = "/api/v1/pointcloud/deviation?project_id={shared}&model_id="
#: The general cases ask about a model.
QUERY = {"/api/v1/pointcloud/deviation": "&model_id=worst"}
START = datetime(2026, 1, 1, tzinfo=UTC)


async def seed(world: World) -> None:
    async def scan(i: int, project: str, tenant: str, status: str, tier: str = "standard") -> str:
        return await world.add(
            "oe_pointcloud_scan_dataset",
            project_id=world.projects[project],
            tenant_id=world.people[tenant],
            status=status,
            accuracy_tier=tier,
            point_count=Decimal(123456789012 * i),
            crs_epsg=25832 if i else None,
            crs_confidence=Decimal("0.9") if i else None,
            bbox_min_lat=Decimal("0.0000001") if i else None,
            bbox_min_lon=Decimal("-13.4") if i else None,
            bbox_json='{"min": [1, 2, 3], "höhe": 2.5}' if i else "{}",
            created_at=START + timedelta(minutes=i),
        )

    world.objects["scan"] = await scan(1, "shared", "ben", "ready")
    other = await scan(0, "shared", "ben", "uploading", tier="survey")
    # Its tenant is not the owner of the project, so nobody sees it.
    world.objects["stray"] = await scan(2, "shared", "ann", "ready")
    world.objects["far_scan"] = await scan(3, "foreign", "ben", "ready")
    # Within, some points out, little covered, over, not measured, exactly at the bound, and one of a stray scan.
    for i, (of, model, rms, out, covered, more) in enumerate(
        (
            (world.objects["scan"], "worst", "4.2", 0, "95.5", {"hole_area": Decimal("0.0000010")}),
            (world.objects["scan"], "worst", "4.2", 12345678901, None, {"deviation_map_uri": "s3://wärme"}),
            (other, "worst", "6.0001", 1, "99", {"confidence": Decimal("0.95")}),
            (world.objects["scan"], "worst", None, 0, None, {}),
            (world.objects["scan"], "patchy", "15", 0, "79.999", {}),
            (world.objects["scan"], "patchy", "15", 0, "80", {}),
            (world.objects["scan"], "Größe 1", None, 5, "10", {}),
            (world.objects["stray"], "patchy", "99", 0, None, {}),
        )
    ):
        await world.add(
            "oe_pointcloud_scan_registration",
            scan_id=of,
            target_ref=model,
            transform_matrix="[]",
            rms_error=rms and Decimal(rms),
            out_of_tolerance_count=Decimal(out),
            coverage_pct=covered and Decimal(covered),
            created_at=START + timedelta(minutes=i),
            **more,
        )


#: Nothing here can be asked before there are rows to name.
EMPTY: list[Case] = []


def verdicts(worst: str, *each: str) -> object:
    return lambda body: body["worst_severity"] == worst and [row["severity"] for row in body["items"]] == list(each)


CASES = [
    Case("the scans of a project", SCANS, check=lambda body: body["total"] == 2),
    Case("one status", SCANS + "&scan_status=ready", check=lambda body: body["total"] == 1),
    Case("an empty status", SCANS + "&scan_status=", check=lambda body: body["total"] == 2),
    Case("a page", SCANS + "&limit=1&offset=1", check=lambda body: len(body["items"]) == 1),
    Case("too large a page", SCANS + "&limit=201", expect=422, by="python"),
    Case("no scans", "/api/v1/pointcloud/scans?project_id={own}", who="lead", check=lambda body: body["total"] == 0),
    Case("how far a model is", DEVIATION + "worst", check=verdicts("over", "unknown", "over", "warning", "within")),
    Case("a model that is covered in part", DEVIATION + "patchy", check=verdicts("warning", "within", "warning")),
    Case("a page without the worst", DEVIATION + "worst&offset=3&limit=1", check=verdicts("within", "within")),
    Case("a model that is not measured", DEVIATION + "Gr%C3%B6%C3%9Fe%201", check=verdicts("unknown", "unknown")),
    Case("a model without scans", DEVIATION + "nothing", check=lambda body: body["has_deviation"] is False),
    Case("no model", DEVIATION, expect=422, by="python"),
    Case("too large a page of alignments", DEVIATION + "worst&limit=201", expect=422, by="python"),
    Case(
        "a model of a foreign project",
        DEVIATION.replace("{shared}", "{foreign}") + "worst",
        who="stranger",
        expect=404,
    ),
    Case("one scan", ONE + "{scan}", check=lambda body: body["bbox_min_lat"] == "0.0000001"),
    Case("a scan of another tenant", ONE + "{stray}", expect=404, by="python"),
    Case("a scan of a foreign project", ONE + "{far_scan}", expect=404, by="python"),
    Case("an unknown scan", ONE + "{nothing}", expect=404, by="python"),
]
