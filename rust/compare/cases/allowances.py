"""Allowances: the roll-up of a project's register."""

from decimal import Decimal

from kit import Case, World

TABLES = ["oe_allowances_drawdown", "oe_allowances_allowance"]
SUMMARY = "/api/v1/allowances/projects/{shared}/summary"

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
    for project, register in (("shared", REGISTER), ("foreign", REGISTER[:1])):
        for kind, currency, held, drawn in register:
            allowance = await world.add(
                "oe_allowances_allowance",
                project_id=world.projects[project],
                label="compare",
                allowance_type=kind,
                currency=currency,
                held_amount=Decimal(held),
            )
            for amount in map(Decimal, drawn):
                await world.add(
                    "oe_allowances_drawdown",
                    allowance_id=allowance,
                    amount=abs(amount),
                    kind="release" if amount < 0 else "drawdown",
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
]
