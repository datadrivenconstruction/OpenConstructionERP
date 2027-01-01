"""Payment release: the payment terms of a contract, stored or by default."""

from datetime import UTC, datetime
from decimal import Decimal

from kit import Case, Reader, World

TABLES = ["oe_payment_release_terms", "oe_contracts_contract", "oe_payment_release_invoice", "oe_finance_invoice"]
ROOT = "/api/v1/payment-release/contracts/{}/terms/"
#: Before every contract of the project, so that the first page of its list stays as it is.
START = datetime(2006, 3, 4, 5, 6, 7, tzinfo=UTC)
ID = "7e757e75-0000-4000-8000-0000000000{:02}"
FULL, BARE, CLIENT, FOREIGN, ODD = (ID.format(i) for i in range(5))
BASE = {ROOT.format("{contract_id}"): ROOT.format(FULL)}


async def contract(world: World, id: str, project: str, **values: object) -> None:
    row = {
        "code": f"K-{id[-2:]}",
        "title": "Contract",
        "contract_type": "lump_sum",
        "counterparty_type": "subcontractor",
        "status": "active",
        "total_value": Decimal("0"),
        "currency": "",
        "retention_percent": Decimal("0"),
        "retention_release_event": "",
        "created_at": START,
        "updated_at": START,
    }
    await world.add("oe_contracts_contract", id=id, project_id=world.projects[project], **{**row, **values})


async def terms(world: World, of: str, project: str, **values: object) -> None:
    row = {
        "invoice_mode": "cumulative",
        "retention_basis": "gross",
        "warranty_enabled": True,
        "warranty_percent": Decimal("5.00"),
        "warranty_release_event": "final_completion",
        "warranty_period_months": 48,
        "discount_enabled": True,
        "discount_percent": Decimal("2.50"),
        "discount_days": 14,
        "discount_applies_to": "final",
        "rounding_enabled": True,
        "rounding_step": Decimal("0.05"),
        "interim_due_days": 21,
        "final_due_days": 30,
        "metadata": '{"release_certificates_enforcement": " Block "}',
        "created_at": START,
        "updated_at": START,
    }
    await world.add("oe_payment_release_terms", contract_id=of, project_id=world.projects[project], **{**row, **values})


async def seed(world: World) -> None:
    event = "defects_period_end"
    await contract(world, FULL, "shared", retention_percent=Decimal("7.5"), retention_release_event=event)
    await contract(world, BARE, "own")
    await contract(world, CLIENT, "own", counterparty_type="client")
    await contract(world, FOREIGN, "foreign")
    await contract(world, ODD, "own")
    await terms(world, FULL, "shared")
    await terms(
        world,
        ODD,
        "own",
        warranty_enabled=False,
        warranty_percent=Decimal("0.00"),
        warranty_period_months=None,
        interim_due_days=None,
        final_due_days=None,
        metadata='{"release_certificates_enforcement": "always"}',
    )
    await releases(world)


EMPTY = [Case("no contract", ROOT.format(FULL), expect=404)]

CASES = [
    Case(
        "terms that are set",
        ROOT.format(FULL),
        check=lambda body: body["terms_set"] and body["release_certificates_enforcement"] == "block",
    ),
    Case("the defaults", ROOT.format(BARE), who="lead", check=lambda body: body["retention_percent"] == "0"),
    Case("nothing switched on", ROOT.format(ODD), who="lead", check=lambda body: body["warranty_percent"] == "0.00"),
    Case("a contract with a client", ROOT.format(CLIENT), expect=409),
    Case("a contract with a client and a stranger", ROOT.format(CLIENT), who="stranger", expect=None),
    Case("a contract of another project", ROOT.format(FOREIGN), expect=404),
    Case("a contract and an administrator", ROOT.format(FOREIGN), who="admin"),
    Case("an unknown contract", ROOT.format(ID.format(99)), expect=404),
    Case("no id", ROOT.format("x"), expect=400, by="python"),
]


PAID, DONE, KEPT, CHARGED, ELSEWHERE, NOWHERE = (ID.format(i) for i in range(11, 17))
ADDED = {"INSERT oe_payment_release_invoice": 1}
CHANGED = {"UPDATE oe_payment_release_invoice": 1}


async def invoice(world: World, id: str, project: str, direction: str = "payable") -> None:
    await world.add(
        "oe_finance_invoice",
        id=id,
        project_id=world.projects[project],
        invoice_direction=direction,
        invoice_number=f"PR-{id[-2:]}",
        invoice_date="2006-03-04",
        currency_code="EUR",
        amount_subtotal=Decimal("10"),
        tax_amount=Decimal("0"),
        retention_amount=Decimal("0"),
        amount_total=Decimal("10"),
        status="approved",
        created_at=START,
        updated_at=START,
    )


async def releases(world: World) -> None:
    await invoice(world, PAID, "own")
    await invoice(world, DONE, "own")
    await invoice(world, KEPT, "own")
    await invoice(world, CHARGED, "own", "receivable")
    await invoice(world, ELSEWHERE, "foreign")
    for of, status in ((DONE, "released"), (KEPT, "open")):
        await world.add(
            "oe_payment_release_invoice",
            invoice_id=of,
            project_id=world.projects["own"],
            kind="final",
            status=status,
            net_deduction=Decimal("5.00"),
            gross_deduction=Decimal("0"),
            net_deduction_note="kept",
            snapshot="{}",
            created_at=START,
            updated_at=START,
        )


def update(
    name: str, of: str, body: dict, expect: int = 200, leaves: dict | None = None, who: str = "lead", **how: object
) -> Case:
    return Case(
        name,
        f"/api/v1/payment-release/invoices/{of}/",
        method="PATCH",
        body=body,
        expect=expect,
        leaves={} if leaves is None else leaves,
        who=who,
        **how,
    )


EVERY = {
    "kind": "daywork",
    "contract_id": BARE,
    "net_deduction": "12.50",
    "net_deduction_note": "scaffold",
    "gross_deduction": 3,
    "gross_deduction_note": "",
}

WRITES = [
    update("an invoice not yet in a release", PAID, {}, leaves=ADDED),
    update("every field of a new release", PAID, EVERY, leaves={
        "INSERT oe_payment_release_invoice": 1,
        "UPDATE oe_payment_release_invoice": 1,
    }),
    update("a new release, sent twice", PAID, {"kind": "final"}, again=200, leaves=ADDED),
    update("another kind", KEPT, {"kind": "credit_note"}, leaves=CHANGED),
    update("the values it has", KEPT, {"kind": "final", "net_deduction": "5", "net_deduction_note": "kept"}),
    update("nulls that leave things be", KEPT, {"kind": None, "net_deduction": None, "gross_deduction": None}),
    update("a note taken away", KEPT, {"net_deduction_note": None}, leaves=CHANGED),
    update("a contract named", KEPT, {"contract_id": BARE}, leaves=CHANGED),
    update("no contract", KEPT, {"contract_id": ""}),
    update("an unknown contract", KEPT, {"contract_id": NOWHERE}, 404),
    update("a client contract", PAID, {"contract_id": CLIENT}, 409),
    update("a contract of a foreign project", KEPT, {"contract_id": FOREIGN}, 409),
    update("a contract id that is none", KEPT, {"contract_id": "x"}, 422, by="python"),
    update("a released invoice", DONE, {"kind": "final"}, 409),
    update("an invoice to a client", CHARGED, {}, 409),
    update("an unknown invoice", NOWHERE, {}, 404),
    update("an invoice of a foreign project", ELSEWHERE, {}, 404),
    update("a field it does not know", KEPT, {"status": "open"}, 422, by="python"),
    update("a negative deduction", KEPT, {"net_deduction": "-1"}, 422, by="python"),
    update("three decimals", KEPT, {"gross_deduction": "1.005"}, 422, by="python"),
    update("a kind that is none", KEPT, {"kind": "advance"}, 422, by="python"),
    update("without the permission", KEPT, {}, 403, who="viewer"),
]
CASES += WRITES

# The record of the first case is in a project only the lead may open.
READERS = dict.fromkeys(
    ("PATCH /api/v1/payment-release/invoices/{invoice_id}/",),
    Reader(("lead",), refused=404, by="rust"),
)
