"""Invoicing units: what the module states and the units of a profile."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_einvoice_zatca_egs_unit"]
ROOT = "/api/v1/einvoice-zatca/"
META = ROOT + "meta"
UNITS = ROOT + "units/"
ID = "7d080000-0000-4000-8000-00000000000{}"
PROFILE, OTHER, FULL, BARE = (ID.format(i) for i in range(1, 5))
UNKNOWN = ID.format(9)
QUERY = {UNITS: f"?profile_id={PROFILE}"}
BASE = {UNITS + "{unit_id}": UNITS + FULL}
LIST = UNITS + QUERY[UNITS]
START = datetime(2026, 5, 6, 7, 8, 9, 120000, tzinfo=UTC)


async def seed(world: World) -> None:
    await world.db.execute("DELETE FROM oe_einvoice_clearance_profile WHERE id = ANY($1)", [PROFILE, OTHER])
    for row in (PROFILE, OTHER):
        await world.add(
            "oe_einvoice_clearance_profile", id=row, company_key=f"compare-{row[-1]}", country="SA", regime="zatca"
        )

    async def unit(at: int, **values: Any) -> None:
        plain = {"profile_id": PROFILE, "unit_key": f"unit {at}", "created_at": START + timedelta(minutes=at)}
        await world.add("oe_einvoice_zatca_egs_unit", **{**plain, **values})

    await unit(
        1,
        id=FULL,
        unit_key="وحدة 1",
        csr_fields=json.dumps({"organization_name": "شركة", "city": "Riyadh"}),
        environment="simulation",
        private_key_encrypted="x",
        signer_config=json.dumps({"url": "https://signer.test", "headers": {"a": "b"}, "timeout": 5}),
        csr_pem="pem",
        compliance_request_id="17",
        production_request_id="18",
        certificate_not_after=START,
        compliance_results=json.dumps({"invoice": {"ok": True}}),
        last_icv=7,
        last_hash="abc=",
        last_error="Fehler – später",
    )
    await unit(2, id=BARE)
    await unit(3, profile_id=OTHER)


def headers_left_out(body: dict[str, Any]) -> bool:
    return body["signer_config"] == {"url": "https://signer.test", "timeout": 5} and body["has_private_key"]


EMPTY = [Case("no units", LIST, check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 50})]
CASES = [
    Case("what the module states", META, check=lambda body: len(body) > 1),
    Case("units of a profile", LIST, check=lambda body: body["total"] == 2 and headers_left_out(body["items"][0])),
    Case("a page", LIST + "&limit=1&offset=1", check=lambda body: body["items"][0]["unit_key"] == "unit 2"),
    Case("units of an unknown profile", f"{UNITS}?profile_id={UNKNOWN}", check=lambda body: body["total"] == 0),
    Case("no profile", UNITS, expect=422, by="python"),
    Case("a page that is too long", LIST + "&limit=201", expect=422, by="python"),
    Case("a unit", UNITS + FULL, check=headers_left_out),
    Case("a bare unit", UNITS + BARE, check=lambda body: body["has_private_key"] is False),
    Case("an unknown unit", UNITS + UNKNOWN, expect=404),
]
