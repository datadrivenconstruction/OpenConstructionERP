"""Back-charges with their amounts, and how one is shared out."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

CHARGE = "oe_cost_recovery_back_charge"
SHARE = "oe_cost_recovery_apportionment"
TABLES = [SHARE, CHARGE]
ROOT = "/api/v1/cost-recovery/projects/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8012-0000000000{:02}"
FULL, DONE, OVER, FOREIGN = (ID.format(i) for i in range(4))
UNKNOWN = ID.format(99)
LIST = ROOT + "{shared}/back-charges"


async def seed(world: World) -> None:
    async def charge(row_id: str, at: int, project: str = "shared", **values: Any) -> None:
        row = {
            "id": row_id,
            "project_id": world.projects[project],
            "source_ref": f"NCR-{at}",
            "responsible_party": "Maurer – Süd",
            "description": "Nacharbeit",
            "basis": "contract",
            "gross_amount": Decimal("1000.05"),
            "chargeable_pct": Decimal("0.5"),
            "currency": "EUR",
            "status": "proposed",
            "recovered_amount": Decimal("0"),
            "metadata": "{}",
            "created_at": START + timedelta(minutes=at, microseconds=1200),
            **values,
        }
        await world.add(CHARGE, **row)

    await charge(
        FULL,
        1,
        recovered_amount=Decimal("100.01"),
        metadata=json.dumps({"traceability_band": "high"}),
        agreed_at="2026-05-06T07:08:09+00:00",
        subcontractor_id=UNKNOWN,
        contact_id=UNKNOWN,
        ncr_id=UNKNOWN,
        punch_item_id=UNKNOWN,
    )
    await charge(DONE, 2, status="recovered", recovered_at="2026-05-07")
    await charge(OVER, 3, chargeable_pct=Decimal("1.5"), recovered_amount=Decimal("5000"))
    await charge(FOREIGN, 4, "foreign")
    # A record in every project the project cases open.
    world.objects |= {"back_charge_id_shared": FULL, "back_charge_id_foreign": FOREIGN}
    for at, project in ((6, "own"), (7, "company"), (8, "archived")):
        world.objects[f"back_charge_id_{project}"] = ID.format(at)
        await charge(ID.format(at), at, project)
    for at, (pct, amount) in enumerate([("0.6667", "333.35"), ("0.3333", "166.68")]):
        await world.add(
            SHARE,
            back_charge_id=FULL,
            project_id=world.projects["shared"],
            party=f"party {at}",
            basis="",
            share_pct=Decimal(pct),
            share_amount=Decimal(amount),
            currency="EUR",
            metadata="{}",
            created_at=START + timedelta(minutes=at),
        )


CASES = [
    Case(
        "back-charges in order",
        LIST,
        check=lambda body: (
            [row["chargeable_amount"] for row in body] == ["500.03", "500.03", "1000.05"]
            and [row["outstanding"] for row in body] == ["400.02", "0.00", "0.00"]
        ),
    ),
    Case("back-charges, German", LIST, headers={"Accept-Language": "de"}),
    Case("back-charges of a foreign project", ROOT + "{foreign}/back-charges", who="stranger", expect=404),
    Case("back-charges, a role without the permission", LIST, who="nobody", expect=403),
    Case("back-charges, no sign-in", LIST, who=None, expect=401),
    Case("a share-out", f"{LIST}/{FULL}/apportionment", check=lambda body: body["share_total"] == "500.03"),
    Case("a share-out of nothing", f"{LIST}/{DONE}/apportionment", check=lambda body: body["share_total"] == "0.00"),
    Case("a share-out of another project", f"{LIST}/{FOREIGN}/apportionment", expect=404, by="python"),
    Case("a share-out, unknown", f"{LIST}/{UNKNOWN}/apportionment", expect=404, by="python"),
    Case("a share-out, an id that is none", f"{LIST}/nothing/apportionment", expect=400, by="python"),
    Case("a share-out, a role without the permission", f"{LIST}/{FULL}/apportionment", who="nobody", expect=403),
    Case(
        "a share-out of a foreign project",
        ROOT + "{foreign}/back-charges/" + FOREIGN + "/apportionment",
        who="stranger",
        expect=404,
    ),
]
EMPTY = []
LARGE = []
