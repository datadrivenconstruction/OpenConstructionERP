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
FIRM = ID.format(90)
MINE = ROOT + "{mine}/"
PORTFOLIO = "/api/v1/cost-recovery/recovery-performance"
UNKNOWN = ID.format(99)
LIST = ROOT + "{shared}/back-charges"

QUERY = {"/api/v1/cost-recovery/projects/{project_id}/pending-backcharges": "?subcontractor_id=" + FIRM}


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
    # What the summaries add up, in a project of its own: two currencies, every status and band.
    agreed = [ID.format(i) for i in (21, 22, 23)]
    for at, row_id in enumerate(agreed):
        await charge(
            row_id,
            21 + at,
            "mine",
            status="agreed",
            subcontractor_id=FIRM,
            currency="CHF" if at == 2 else "EUR",
            gross_amount=Decimal("999.99"),
            chargeable_pct=Decimal("1"),
            recovered_amount=Decimal("99.99"),
            metadata=json.dumps({"traceability_band": [" Strong ", "moderate", None][at]}),
        )
    for at, status in enumerate(["waived", "absorbed", "recovered", "disputed"]):
        await charge(
            ID.format(24 + at),
            24 + at,
            "mine",
            status=status,
            responsible_party="  " if at % 2 else "Zimmerer",
            recovered_amount=Decimal(at),
            metadata=json.dumps({"traceability_band": "strong" if at < 2 else 7}),
        )
    # One agreed charge shared out, partly to the firm by its id, partly to the responsible party.
    for at, (party, amount) in enumerate([(FIRM.upper(), "333.33"), (" maurer – SÜD ", "100"), ("Other", "566.66")]):
        await world.add(
            SHARE,
            back_charge_id=agreed[1],
            project_id=world.projects["mine"],
            party=party,
            basis="",
            share_pct=Decimal("0.3"),
            share_amount=Decimal(amount),
            currency="EUR",
            metadata="{}",
            created_at=START + timedelta(minutes=30 + at),
        )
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
    Case("the ledger", MINE + "recovery-ledger", check=lambda body: body["item_count"] == 7),
    Case("the ledger of the shared project", ROOT + "{shared}/recovery-ledger"),
    Case("the ledger of no charge", ROOT + "{own}/recovery-ledger", who="lead"),
    Case("the ledger of a foreign project", ROOT + "{foreign}/recovery-ledger", who="stranger", expect=404),
    Case("the ledger, a role without the permission", MINE + "recovery-ledger", who="nobody", expect=403),
    Case("the ledger, no sign-in", MINE + "recovery-ledger", who=None, expect=401),
    Case("how much comes back", MINE + "recovery-performance", check=lambda body: body["item_count"] == 7),
    Case("how much comes back, shared", ROOT + "{shared}/recovery-performance"),
    Case("how much comes back, foreign", ROOT + "{foreign}/recovery-performance", who="stranger", expect=404),
    Case("the portfolio", PORTFOLIO),
    Case("the portfolio of the administrator", PORTFOLIO, who="admin"),
    Case("the portfolio of an outsider", PORTFOLIO, who="stranger"),
    Case("the portfolio of a company member", PORTFOLIO, who="clerk"),
    Case("the portfolio, a role without the permission", PORTFOLIO, who="nobody", expect=403),
    Case("the portfolio, no sign-in", PORTFOLIO, who=None, expect=401),
    Case(
        "what a firm owes",
        MINE + "pending-backcharges?subcontractor_id=" + FIRM,
        check=lambda body: len(body["items"]) == 3,
    ),
    Case("what an unknown firm owes", MINE + "pending-backcharges?subcontractor_id=" + UNKNOWN),
    Case("what a firm owes, no firm named", MINE + "pending-backcharges", expect=422, by="python"),
    Case(
        "what a firm owes, foreign",
        ROOT + "{foreign}/pending-backcharges?subcontractor_id=" + FIRM,
        who="stranger",
        expect=404,
    ),
]
EMPTY = []
LARGE = []
