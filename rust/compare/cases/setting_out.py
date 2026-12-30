"""Setting out: settings, requests with their stakes, the records of a stake and the counts."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import Case, World

ROOT = "/api/v1/setting-out/"
SETTINGS = ROOT + "projects/{shared}/settings"
REQUESTS = ROOT + "projects/{shared}/requests"
SUMMARY = ROOT + "projects/{shared}/summary"
ONE, STAKE_RECORDS = ROOT + "requests/{stakeout_full}", ROOT + "stakes/{stake_full}/records"

TABLES = [
    "oe_setting_out_record",
    "oe_setting_out_point",
    "oe_setting_out_request",
    "oe_setting_out_settings",
]
MEASURES = (Decimal("500000.1234"), Decimal("0"), Decimal("-12.5"), Decimal("0.001"), Decimal("7"))


async def seed(world: World) -> None:
    start = datetime(2026, 3, 1, 8, 0, 0, tzinfo=UTC)
    ticks = iter(range(1, 10000))

    async def add(table: str, **values: object) -> str:
        moment = start + timedelta(seconds=next(ticks), microseconds=7)
        return await world.add(table, created_at=moment, updated_at=moment, **values)

    shared, mine = world.projects["shared"], world.projects["mine"]
    await add("oe_setting_out_settings", project_id=shared, default_tolerance_key="din:Ü", auto_ncr=True)

    async def request(name: str, project: str, code: str, points: int) -> None:
        full = points > 3
        row = await add(
            "oe_setting_out_request",
            project_id=project,
            code=code,
            name=f"Absteckung {name} Ü",
            item_type="other",
            tolerance_key="k" if full else "",
            tolerance_label="",
            tolerance_source="",
            tolerance_reference="DIN 18202" if full else "",
            tol_h_mm=Decimal("5.0") if full else None,
            tol_v_mm=Decimal("0.0") if full else None,
            alignment=json.dumps({"name": "A1", "start": 0.0, "parts": [1, 2.5]}) if full else None,
            note="",
        )
        world.objects[f"stakeout_{name}"] = row
        for i in range(points):
            point = await add(
                "oe_setting_out_point",
                project_id=project,
                request_id=row,
                point_id=f"P{points - i:02d}",
                design_e=MEASURES[i % 5],
                design_n=MEASURES[(i + 1) % 5],
                design_z=MEASURES[(i + 2) % 5] if i % 2 else None,
                chainage=Decimal("100.5") if i % 2 else None,
                offset_m=None,
                code="",
                sort_order=i // 3,
            )
            if i == 3 or i == 0:
                world.objects[f"stake_{name}" if i == 3 else f"stake_{name}_bare"] = point
            # None, one and several records per stake, the later one with another verdict.
            for n in range(i % 4):
                await add(
                    "oe_setting_out_record",
                    project_id=project,
                    request_id=row,
                    point_id=point,
                    measured_e=MEASURES[(i + n) % 5],
                    measured_n=MEASURES[n % 5],
                    measured_z=None if n == 1 else MEASURES[2],
                    de_mm=Decimal("1.5"),
                    dn_mm=Decimal("0.0"),
                    d_mm=Decimal("-1.5"),
                    dz_mm=None if n else Decimal("2.0"),
                    tol_h_mm=Decimal("5.0"),
                    tol_v_mm=None,
                    verdict=("pass", "fail", "no_tolerance")[(i + n) % 3],
                    measured_by="Vermessung",
                    measured_at=start + timedelta(days=n, hours=i),
                    note="Ü" if n else "",
                    ncr_id=f"ncr-{i}" if (i + n) % 3 == 1 else None,
                    deviation_accepted_at=start if n == 2 else None,
                    deviation_accepted_by="lead" if n == 2 else "",
                )

    await request("full", shared, "SO-002", 9)
    await request("bare", shared, "SO-001", 0)
    await request("small", shared, "SO-003", 2)
    await request("foreign", world.projects["foreign"], "SO-001", 3)
    await request("elsewhere", mine, "SO-001", 1)


EMPTY = [
    Case("settings, none kept", SETTINGS),
    Case("requests, none", REQUESTS, check=lambda b: b["total"] == 0),
    Case("counts, none", SUMMARY, check=lambda b: b["requests"] == 0),
]

CASES = [
    Case("settings", SETTINGS, check=lambda b: b["auto_ncr"] is True),
    Case("settings, none kept", ROOT + "projects/{mine}/settings", check=lambda b: b["auto_ncr"] is False),
    Case("settings, foreign project", ROOT + "projects/{foreign}/settings", expect=404),
    Case("requests", REQUESTS, check=lambda b: b["total"] == 3 and b["items"][1]["fail_count"] > 0),
    Case("requests, one page", REQUESTS + "?limit=1&offset=1", check=lambda b: len(b["items"]) == 1),
    Case("requests, past the end", REQUESTS + "?offset=99", check=lambda b: b["items"] == []),
    Case("requests, limit too high", REQUESTS + "?limit=5001", expect=422, by="python"),
    Case("requests, foreign project", ROOT + "projects/{foreign}/requests", expect=404),
    Case("requests, unknown project", ROOT + "projects/{none}/requests", expect=404),
    Case("counts", SUMMARY, check=lambda b: b["requests"] == 3 and b["ncr_drafts"] > 0),
    Case("counts, foreign project", ROOT + "projects/{foreign}/summary", expect=404),
    Case("request", ONE, check=lambda b: len(b["stakes"]) == 9),
    Case("request, no stakes", ROOT + "requests/{stakeout_bare}", check=lambda b: b["stakes"] == []),
    Case("request, foreign project", ROOT + "requests/{stakeout_foreign}", expect=404),
    Case("request, unknown id", ROOT + "requests/{none}", expect=404, by="python"),
    Case("records", STAKE_RECORDS, check=lambda b: b["total"] == 3),
    Case("records, several", ROOT + "stakes/{stake_full}/records?limit=1", check=lambda b: len(b["items"]) == 1),
    Case("records, none yet", ROOT + "stakes/{stake_full_bare}/records", check=lambda b: b["total"] == 0),
    Case("records, foreign project", ROOT + "stakes/{stake_foreign_bare}/records", expect=404),
    Case("records, unknown id", ROOT + "stakes/{none}/records", expect=404, by="python"),
]
