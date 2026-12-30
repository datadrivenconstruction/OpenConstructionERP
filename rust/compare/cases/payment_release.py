"""Payment release: the payment terms of a contract, stored or by default."""

from datetime import UTC, datetime
from decimal import Decimal

from kit import Case, World

TABLES = ["oe_payment_release_terms", "oe_contracts_contract"]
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
