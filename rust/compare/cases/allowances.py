"""Allowances: the roll-up of a project's register."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import Case, World, at_once, removal_cases

TABLES = ["oe_allowances_drawdown", "oe_allowances_allowance"]
ROOT = "/api/v1/allowances"
SUMMARY = ROOT + "/projects/{shared}/summary"
ID = "c4c4c4c4-0000-4000-8000-0000000000{:02}"
FIRST, FOREIGN = ID.format(0), ID.format(50)
BASE = {
    ROOT + "/items/{allowance_id}": f"{ROOT}/items/{FIRST}",
    ROOT + "/items/{allowance_id}/drawdowns": f"{ROOT}/items/{FIRST}/drawdowns",
}
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)

#: Type, currency, held, and what was drawn (a negative amount is a release).
REGISTER = [
    ("contingency", "EUR", "10.0000", ["10.0010"]),
    ("provisional_sum", "EUR", "1000.0050", ["250.5050", "-50.0000"]),
    ("provisional_sum", "EUR", "0.0000", []),
    ("zz_unknown", "EUR", "1.0000", []),
    ("aa_unknown", "EUR", "1.0000", []),
    ("pc_sum", "USD", "500.0000", ["700.0000"]),
    ("pc_sum", "AED", "500.0000", []),
    ("pc_sum", "CHF", "0.0000", []),
    ("contingency", "", "99999999999999.9999", ["0.0001"]),
]


async def seed(world: World) -> None:
    for project, register, first in (("shared", REGISTER, 0), ("foreign", REGISTER[:1], 50)):
        for order, (kind, currency, held, drawn) in enumerate(register):
            allowance = await world.add(
                "oe_allowances_allowance",
                id=ID.format(first + order),
                created_at=START + timedelta(minutes=order),
                project_id=world.projects[project],
                label="compare",
                allowance_type=kind,
                currency=currency,
                held_amount=Decimal(held),
            )
            for minutes, amount in enumerate(map(Decimal, drawn)):
                await world.add(
                    "oe_allowances_drawdown",
                    created_at=START + timedelta(minutes=minutes),
                    allowance_id=allowance,
                    amount=abs(amount),
                    kind="release" if amount < 0 else "drawdown",
                )
    world.objects |= {"allowance_id_shared": FIRST, "allowance_id_foreign": FOREIGN}
    for place in ("own", "company", "archived"):
        world.objects[f"allowance_id_{place}"] = await world.add(
            "oe_allowances_allowance",
            project_id=world.projects[place],
            label=place,
            allowance_type="contingency",
            currency="EUR",
            held_amount=Decimal("5"),
        )


def rolled_up(body: dict) -> bool:
    euro = next(row for row in body["by_currency"] if row["currency"] == "EUR")
    return (
        [row["currency"] for row in body["by_currency"]] == ["", "EUR", "AED", "USD", "CHF"]
        and [row["allowance_type"] for row in euro["by_type"]]
        == ["provisional_sum", "contingency", "aa_unknown", "zz_unknown"]
        and euro["by_type"][0]["remaining"] == "799.50"
        and euro["by_type"][1]["remaining"] == "-0.00"
        and body["allowance_count"] == len(REGISTER)
    )


EMPTY = [
    Case(
        "an empty register",
        SUMMARY,
        check=lambda body: (body["by_currency"], body["primary_currency"], body["allowance_count"]) == ([], "", 0),
    )
]
CASES = [
    Case("a register in several currencies", SUMMARY, check=rolled_up),
    Case("another project", SUMMARY.replace("shared", "foreign"), who="ben", check=lambda b: b["allowance_count"] == 1),
    Case("the list", ROOT + "/projects/{shared}", check=lambda body: len(body) == len(REGISTER)),
    Case("an overdrawn record", f"{ROOT}/items/{FIRST}", check=lambda body: body["remaining"] == "-0.00"),
    Case("a record with a release", f"{ROOT}/items/{ID.format(1)}", check=lambda body: body["drawdown_count"] == 2),
    Case("nothing drawn", f"{ROOT}/items/{ID.format(2)}", check=lambda body: body["drawn"] == "0.00"),
    Case("its drawdowns", f"{ROOT}/items/{ID.format(1)}/drawdowns", check=lambda body: len(body) == 2),
    Case("no drawdowns", f"{ROOT}/items/{ID.format(2)}/drawdowns", check=lambda body: body == []),
    Case("someone else's record", f"{ROOT}/items/{FOREIGN}", expect=404),
    Case("someone else's drawdowns", f"{ROOT}/items/{FOREIGN}/drawdowns", expect=404),
    Case("unknown record", f"{ROOT}/items/{ID.format(99)}", expect=404, by="python"),
]


ONE = ROOT + "/items/{}"
RECORDS = {"DELETE " + ROOT + "/items/{allowance_id}": True}
CASES += removal_cases(ONE, FIRST, FOREIGN, without="viewer")
CASES.append(at_once(ONE, FIRST))
