"""Reality-capture scans: the register of a project and one scan."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import Case, World

TABLES = ["oe_pointcloud_scan_dataset"]
SCANS = "/api/v1/pointcloud/scans?project_id={shared}"
ONE = "/api/v1/pointcloud/scans/"
START = datetime(2026, 1, 1, tzinfo=UTC)


async def seed(world: World) -> None:
    async def scan(i: int, project: str, tenant: str, status: str) -> str:
        return await world.add(
            "oe_pointcloud_scan_dataset",
            project_id=world.projects[project],
            tenant_id=world.people[tenant],
            status=status,
            point_count=Decimal(123456789012 * i),
            crs_epsg=25832 if i else None,
            crs_confidence=Decimal("0.9") if i else None,
            bbox_min_lat=Decimal("0.0000001") if i else None,
            bbox_min_lon=Decimal("-13.4") if i else None,
            bbox_json='{"min": [1, 2, 3], "höhe": 2.5}' if i else "{}",
            created_at=START + timedelta(minutes=i),
        )

    world.objects["scan"] = await scan(1, "shared", "ben", "ready")
    await scan(0, "shared", "ben", "uploading")
    # Its tenant is not the owner of the project, so nobody sees it.
    world.objects["stray"] = await scan(2, "shared", "ann", "ready")
    world.objects["far_scan"] = await scan(3, "foreign", "ben", "ready")


#: Nothing here can be asked before there are rows to name.
EMPTY: list[Case] = []

CASES = [
    Case("the scans of a project", SCANS, check=lambda body: body["total"] == 2),
    Case("one status", SCANS + "&scan_status=ready", check=lambda body: body["total"] == 1),
    Case("an empty status", SCANS + "&scan_status=", check=lambda body: body["total"] == 2),
    Case("a page", SCANS + "&limit=1&offset=1", check=lambda body: len(body["items"]) == 1),
    Case("too large a page", SCANS + "&limit=201", expect=422, by="python"),
    Case("no scans", "/api/v1/pointcloud/scans?project_id={own}", who="lead", check=lambda body: body["total"] == 0),
    Case("one scan", ONE + "{scan}", check=lambda body: body["bbox_min_lat"] == "0.0000001"),
    Case("a scan of another tenant", ONE + "{stray}", expect=404, by="python"),
    Case("a scan of a foreign project", ONE + "{far_scan}", expect=404, by="python"),
    Case("an unknown scan", ONE + "{nothing}", expect=404, by="python"),
]
