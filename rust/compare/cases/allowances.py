"""Allowances: the roll-up of a project's register."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World, at_once, removal_cases

TABLES = ["oe_allowances_drawdown", "oe_allowances_allowance"]
ROOT = "/api/v1/allowances"
SUMMARY = ROOT + "/projects/{shared}/summary"
ID = "c4c4c4c4-0000-4000-8000-0000000000{:02}"
FIRST, FOREIGN = ID.format(0), ID.format(50)
#: A drawdown, by its allowance and its place in it.
DRAWN = "c4c4c4c4-0000-4000-9000-00000000{:02}{:02}"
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
                    id=DRAWN.format(first + order, minutes),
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
DRAWDOWN = ROOT + "/drawdowns/{}"
NEW, MORE = ROOT + "/projects/{shared}", ONE + "/drawdowns"
RECORDS = {
    "DELETE " + ROOT + "/items/{allowance_id}": True,
    "PATCH " + ROOT + "/items/{allowance_id}": True,
    "POST " + ROOT + "/items/{allowance_id}/drawdowns": True,
}
BASE["DELETE " + ROOT + "/drawdowns/{drawdown_id}"] = DRAWDOWN.format(DRAWN.format(0, 0))
BODY = {
    "POST " + ROOT + "/projects/{project_id}": {"label": "Kitchen", "held_amount": "100", "currency": "EUR"},
    "PATCH " + ROOT + "/items/{allowance_id}": {"label": "Kitchen"},
    "POST " + ROOT + "/items/{allowance_id}/drawdowns": {"amount": "0.5"},
}
CASES += removal_cases(ONE, FIRST, FOREIGN, without="viewer")
CASES.append(at_once(ONE, FIRST))
CASES += removal_cases(DRAWDOWN, DRAWN.format(0, 0), DRAWN.format(50, 0), without="viewer")
CASES.append(at_once(DRAWDOWN, DRAWN.format(0, 0)))

GERMAN = {"Accept-Language": "de"}
UNKNOWN = ID.format(99)
#: Held in a register: a release, no currency and far too much, drawn beyond what is held, untouched.
RELEASED, UNSTATED, BEYOND, UNTOUCHED = (ID.format(at) for at in (1, 8, 5, 6))


def write(method: str, path: str, table: str, body: Any, expect: int, **how: Any) -> dict[str, Any]:
    verb = "UPDATE " if method == "PATCH" else "INSERT "
    how.setdefault("leaves", {verb + table: 1} if expect in (200, 201) else {})
    return {"path": path, "method": method, "body": body, "expect": expect, **how}


def new(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    path = how.pop("path", NEW)
    return Case(f"a new allowance: {name}", **write("POST", path, "oe_allowances_allowance", body, expect, **how))


def patch(name: str, record: str, body: Any, expect: int = 200, **how: Any) -> Case:
    how = write("PATCH", ONE.format(record), "oe_allowances_allowance", body, expect, **how)
    return Case(f"change an allowance: {name}", **how)


def draw(name: str, record: str, body: Any, expect: int = 201, **how: Any) -> Case:
    how = write("POST", MORE.format(record), "oe_allowances_drawdown", body, expect, **how)
    return Case(f"draw: {name}", **how)


def warned(*rules: str) -> Any:
    names = ["allowances." + rule for rule in rules]
    return lambda body: [found["rule_id"] for found in body["validation_warnings"]] == names


CASES += [
    new(
        "every field",
        {
            "label": " Küche ",
            "allowance_type": "pc_sum",
            "held_amount": "1000.005",
            "currency": " eur",
            "notes": " bis Mai ",
        },
        check=lambda b: (b["held_amount"], b["currency"], b["notes"]) == ("1000.01", "EUR", "bis Mai"),
    ),
    new("a label only", {"label": "Kitchen"}, check=lambda b: b["held_amount"] == "0.00"),
    new("a number", {"label": "Kitchen", "held_amount": 12.5, "currency": "EUR", "notes": None}),
    new("no currency", {"label": "Kitchen", "held_amount": "5"}, check=warned("currency_present")),
    new("no currency, German", {"label": "Kitchen", "held_amount": "5"}, headers=GERMAN),
    new("no label", {"held_amount": "5", "currency": "EUR"}, 422),
    new("a blank label, German", {"label": "  "}, 422, headers=GERMAN),
    new("the most", {"label": "Kitchen", "held_amount": "1000000000000", "currency": "EUR"}),
    new("too much", {"label": "Kitchen", "held_amount": "1000000000000.01", "currency": "EUR"}, 422),
    new("below zero", {"label": "Kitchen", "held_amount": "-1"}, 422, by="python"),
    new("no amount", {"label": "Kitchen", "held_amount": "much"}, 422, by="python"),
    new("a null amount", {"label": "Kitchen", "held_amount": None}, 422, by="python"),
    new("a type that is none", {"label": "Kitchen", "allowance_type": "other"}, 422, by="python"),
    new("a currency of four letters", {"label": "Kitchen", "currency": "EURO"}, 422, by="python"),
    new("a role without the permission", {"label": "Kitchen"}, 403, who="viewer"),
    new("from outside", {"label": "Kitchen"}, 404, path=ROOT + "/projects/{foreign}", who="stranger"),
    new("sent again", {"label": "Kitchen"}, again=201, leaves={"INSERT oe_allowances_allowance": 2}),
    patch(
        "every field",
        FIRST,
        {
            "label": " Bad ",
            "allowance_type": "provisional_sum",
            "held_amount": "20.255",
            "currency": "chf",
            "notes": "neu",
        },
        check=lambda b: (b["label"], b["held_amount"], b["currency"]) == ("Bad", "20.26", "CHF"),
    ),
    patch("the amount it has", FIRST, {"held_amount": "10"}, leaves={}),
    patch("nothing", FIRST, {}, leaves={}),
    patch("nulls", FIRST, {"label": None, "held_amount": None, "currency": None, "allowance_type": None}, leaves={}),
    patch("the notes go", FIRST, {"notes": None}, leaves={}),
    patch("less than was drawn", RELEASED, {"held_amount": "150"}, check=warned("not_overdrawn")),
    patch("less than was drawn, German", RELEASED, {"held_amount": "150"}, headers=GERMAN),
    patch("drawn beyond it before", BEYOND, {"label": "Tiles"}),
    patch("the currency goes", UNTOUCHED, {"currency": ""}, check=warned("currency_present")),
    patch("a fault of old", UNSTATED, {"label": "Tiles"}),
    patch("a fault of old, changed", UNSTATED, {"held_amount": "2000000000000"}, 422),
    patch("a blank label", FIRST, {"label": " "}, 422),
    patch("below zero", FIRST, {"held_amount": "-1"}, 422, by="python"),
    patch("unknown", UNKNOWN, {"label": "x"}, 404),
    patch("unknown, German", UNKNOWN, {"label": "x"}, 404, headers=GERMAN),
    patch("of another project", FOREIGN, {"label": "x"}, 404, who="stranger"),
    patch("an id that is none", "first", {"label": "x"}, 0, by="python"),
    patch("a role without the permission", FIRST, {"label": "x"}, 403, who="viewer"),
    patch("sent again", FIRST, {"label": "x"}, again=200),
    patch("at once", FIRST, {"label": "x"}, together=4),
    draw(
        "with a note",
        UNTOUCHED,
        {"amount": "12.345", "note": " Fliesen "},
        check=lambda b: (b["amount"], b["note"], b["validation_warnings"]) == ("12.3500", "Fliesen", []),
    ),
    draw("a cent beyond", FIRST, {"amount": "0.01"}, check=warned("not_overdrawn")),
    draw("beyond, German", UNTOUCHED, {"amount": "1234567.89"}, headers=GERMAN),
    draw("beyond, Arabic", UNTOUCHED, {"amount": "1234567.89"}, headers={"Accept-Language": "ar"}),
    draw("beyond as before", BEYOND, {"amount": "1"}, check=warned("not_overdrawn")),
    draw("nothing", FIRST, {}, 422),
    draw("less than a cent, German", FIRST, {"amount": "0.004"}, 422, headers=GERMAN),
    draw("too much", FIRST, {"amount": "1000000000001"}, 422),
    draw("below zero", FIRST, {"amount": "-1"}, 422, by="python"),
    draw("unknown", UNKNOWN, {"amount": "1"}, 404),
    draw("of another project", FOREIGN, {"amount": "1"}, 404, who="stranger"),
    draw("a role without the permission", FIRST, {"amount": "1"}, 403, who="viewer"),
    draw("sent again", UNTOUCHED, {"amount": "1"}, again=201, leaves={"INSERT oe_allowances_drawdown": 2}),
    draw("at once", UNTOUCHED, {"amount": "1"}, together=4, leaves={"INSERT oe_allowances_drawdown": 4}),
]


def undo(name: str, at: int, expect: int, **how: Any) -> Case:
    path = DRAWDOWN.format(DRAWN.format(1, at))
    return Case(f"take a drawdown back: {name}", path, method="DELETE", expect=expect, who="manager", **how)


CASES += [
    undo("a release", 1, 204),
    undo("what a release handed back", 0, 422, leaves={}),
    undo("what a release handed back, German", 0, 422, headers=GERMAN, leaves={}),
]
