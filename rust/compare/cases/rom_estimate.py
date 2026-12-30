"""Conceptual estimates: the reference data and what a project has saved."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_rom_estimate_estimate"]
ROOT = "/api/v1/rom-estimate/"
REFERENCE = ROOT + "reference/"
LIST = ROOT + "projects/{shared}/estimates/"
START = datetime(2026, 5, 6, 7, 8, 9, 120000, tzinfo=UTC)
ELEMENT = {"key": "shell", "label": "Rohbau", "cost_share_pct": "40.00", "rate_per_m2": "0.0000001", "amount": "1200"}


async def seed(world: World) -> None:
    async def estimate(at: int, project: str = "shared", **values: Any) -> None:
        row = {
            "project_id": world.projects[project],
            "name": f"estimate {at}",
            "building_type": "office",
            "quality": "standard",
            "region": "DE",
            "currency": "EUR",
            "gross_floor_area": "1200.50",
            "gfa_unit": "m2",
            "cost_per_m2": "2500",
            "total_cost": "3001250.00",
            "estimate_class": "Class 5",
            "accuracy_low_pct": "-30",
            "accuracy_high_pct": "50.0",
            "accuracy_low_amount": "2100875.00",
            "accuracy_high_amount": "4501875.00",
            "breakdown": json.dumps([ELEMENT]),
            "created_at": START + timedelta(minutes=at),
        }
        await world.add("oe_rom_estimate_estimate", **{**row, **values})

    await estimate(1, name="Büro Süd", created_by=world.people["ann"])
    await estimate(2, building_type="something_else", breakdown="[]", currency="")
    await estimate(3, total_cost="0", created_at=START.replace(microsecond=0))
    await estimate(4, "foreign")
    await estimate(5, "mine", total_cost="1E+3")


EMPTY = [Case("nothing saved", LIST, check=lambda body: body == [])]
CASES = [
    Case("the reference", REFERENCE, check=lambda body: len(body["building_types"]) > 3),
    Case(
        "newest first",
        LIST,
        check=lambda body: (
            [row["name"] for row in body] == ["estimate 2", "Büro Süd", "estimate 3"]
            and body[0]["building_type_label"] == "something_else"
            and body[1]["elements"][0]["rate_per_m2"] == "0.0000001"
        ),
    ),
    Case("a page", LIST + "?limit=1&offset=1", check=lambda body: [row["name"] for row in body] == ["Büro Süd"]),
    Case("a page after the end", LIST + "?offset=100", check=lambda body: body == []),
    Case("a page that is too long", LIST + "?limit=101", expect=422, by="python"),
    Case("a number with an exponent", ROOT + "projects/{mine}/estimates/", by="python"),
]
