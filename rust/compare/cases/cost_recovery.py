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

# ── Writes, with the rules of the module ──

ONE = ROOT + "{project_id}/back-charges/{back_charge_id}"
BASE = {"PATCH " + ONE: ONE.format(project_id="{shared}", back_charge_id="{back_charge_id_shared}")}
BODY = {
    "PATCH " + ONE: {"description": "Geändert"},
    "PUT " + ONE + "/apportionment": {"shares": [{"party": "Nord", "share_pct": "1"}]},
}
GERMAN = {"Accept-Language": "de"}
AGREED, SPLIT, SWISS, WAIVED, ABSORBED, RECOVERED, DISPUTED = (ID.format(i) for i in range(21, 28))
CHANGED = {"UPDATE " + CHARGE: 1}


def patch(name: str, row_id: str, body: Any, expect: int = 200, **how: Any) -> Case:
    how.setdefault("leaves", CHANGED if expect < 300 else {})
    path = how.pop("project", MINE) + "back-charges/" + row_id
    return Case(f"change a charge: {name}", path, method="PATCH", body=body, expect=expect, **how)


def split(name: str, row_id: str, shares: Any, expect: int = 200, gone: int = 0, **how: Any) -> Case:
    if expect < 300:
        how.setdefault("leaves", {"INSERT " + SHARE: len(shares)} | ({"DELETE " + SHARE: gone} if gone else {}))
    path = how.pop("project", MINE) + f"back-charges/{row_id}/apportionment"
    how.setdefault("leaves", {})
    return Case(f"split a charge: {name}", path, method="PUT", body={"shares": shares}, expect=expect, **how)


def share(party: Any, pct: Any, **more: Any) -> dict[str, Any]:
    return {"party": party, "share_pct": pct, **more}


HALVES = [share("Nord", "0.5"), share("Süd", 0.5)]
WRITES = [
    patch(
        "every field, recovered",
        AGREED,
        {
            "responsible_party": " Neu ",
            "description": "Riss\nim Estrich",
            "basis": "§ 13",
            "gross_amount": "1200.5",
            "chargeable_pct": "0.75",
            "recovered_amount": 120,
            "status": "recovered",
        },
        check=lambda b: b["outstanding"] == "0.00" and not b["is_open"] and b["recovered_at"],
    ),
    patch("more digits than the columns keep", AGREED, {"gross_amount": 1000.125, "chargeable_pct": "0.99995"}),
    patch("the same, written longer", FULL, {"gross_amount": "1000.050"}, project=ROOT + "{shared}/", leaves={}),
    patch("nothing", AGREED, {}, leaves={}),
    patch("a dispute", AGREED, {"status": "disputed"}, headers=GERMAN),
    patch("agreed, though it never named a party", DISPUTED, {"status": "agreed"}, check=lambda b: b["agreed_at"]),
    patch("a status of old", ABSORBED, {"description": "x"}),
    patch("a split charge", SPLIT, {"basis": "contract, 4.2"}),
    patch("a split charge, another amount", SPLIT, {"gross_amount": "500"}, 422),
    patch("a split charge, another amount, German", SPLIT, {"gross_amount": "1234567.895"}, 422, headers=GERMAN),
    patch("a closed one is agreed", WAIVED, {"status": "agreed"}, 422),
    patch("a closed one is agreed, German", RECOVERED, {"status": "agreed"}, 422, headers=GERMAN),
    patch("agreed becomes proposed", AGREED, {"status": "proposed"}, 422),
    patch("more comes back than is charged", AGREED, {"recovered_amount": "1200"}, 422),
    patch("below zero, German", AGREED, {"gross_amount": "-5"}, 422, headers=GERMAN),
    patch("more than all of it", SWISS, {"chargeable_pct": "1.5"}, 422),
    patch("too large", SWISS, {"gross_amount": "1000000000001"}, 422),
    patch("no party", AGREED, {"responsible_party": "  "}, 422),
    patch("the link to the firm goes", AGREED, {"subcontractor_id": None}, by="python"),
    patch("an unknown firm", AGREED, {"subcontractor_id": UNKNOWN}, 400, by="python"),
    patch("a status that is none", AGREED, {"status": "absorbed"}, 422, by="python"),
    patch("an amount that is none", AGREED, {"gross_amount": "much"}, 422, by="python"),
    patch("unknown", UNKNOWN, {"basis": "x"}, 404),
    patch("of another project", FULL, {"basis": "x"}, 404, headers=GERMAN),
    patch("an id that is none", "nothing", {"basis": "x"}, 400, by="python"),
    patch("a role without the permission", AGREED, {"basis": "x"}, 403, who="viewer"),
    patch("from outside", FOREIGN, {"basis": "x"}, 404, project=ROOT + "{foreign}/", who="stranger"),
    patch("sent again", AGREED, {"basis": "x"}, again=200),
    patch("at once", AGREED, {"basis": "x"}, together=4),
    split("two parties", AGREED, HALVES, check=lambda b: b["share_total"] == "999.99"),
    split(
        "what rounding leaves over",
        AGREED,
        [share(party, "0.3333") for party in "ABC"],
        check=lambda b: [s["share_amount"] for s in b["shares"]] == ["333.39", "333.30", "333.30"],
    ),
    split("a new split", SPLIT, HALVES, gone=3),
    split(
        "a party named twice, and none",
        AGREED,
        [share(" Nord ", "0.3"), {"share_pct": "0.4", "basis": " § 4 "}, share("Nord", 0.3, basis="LV")],
        leaves={"INSERT " + SHARE: 2},
        check=lambda b: [s["party"] for s in b["shares"]] == ["Nord", "unassigned"],
    ),
    split("the charge names no party", ABSORBED, HALVES, 422),
    split("the charge names no party, German", DISPUTED, HALVES, 422, headers=GERMAN),
    split("a charge of more than all", OVER, HALVES, 422, project=ROOT + "{shared}/"),
    split("a charge of more than all, German", OVER, HALVES, 422, project=ROOT + "{shared}/", headers=GERMAN),
    split("not the whole", AGREED, [share("Nord", "0.9")], 422, by="python"),
    split("a part below zero", AGREED, [share("Nord", "1.5"), share("Süd", "-0.5")], 422, by="python"),
    split("no party", AGREED, [], 422, by="python"),
    split("no list", AGREED, "Nord", 422, by="python"),
    split("unknown", UNKNOWN, HALVES, 404),
    split("of another project", FULL, HALVES, 404, headers=GERMAN),
    split("a role without the permission", AGREED, HALVES, 403, who="viewer"),
    split("from outside", FOREIGN, HALVES, 404, project=ROOT + "{foreign}/", who="stranger"),
    split("sent again", AGREED, HALVES, again=200, leaves={"INSERT " + SHARE: 4, "DELETE " + SHARE: 2}),
]
CASES += WRITES

EMPTY = []
LARGE = []
