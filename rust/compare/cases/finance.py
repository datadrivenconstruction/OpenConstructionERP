"""Earned value, the chart of accounts, connectors, the invoice inbox and the Turkish e-invoice fields."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, Reader, World, as_sent

ID = "8a6f0000-0000-4000-8000-{:012}"
APART = ID.format(950)
#: A project in which nobody has booked anything, whatever the seeds of other files bring.
UNTOUCHED = ID.format(949)
FOREIGN_CONNECTOR, CONNECTOR, BARE_CONNECTOR, COMPANY_CONNECTOR = (ID.format(at) for at in range(951, 955))
LOG, FOREIGN_LOG, BARE_LOG = (ID.format(at) for at in range(955, 958))
INVOICE, CLAIMED, WITH_BLOCK, FOREIGN_INVOICE = (ID.format(at) for at in range(960, 964))
CLAIM = ID.format(970)
UNKNOWN = ID.format(999)
BUDGET_IDS = [ID.format(at) for at in range(930, 934)]
BATCHES_IDS = [ID.format(942), ID.format(943)]
WBS, CONTACT, CAPTURE, FOREIGN_CAPTURE = (ID.format(at) for at in range(935, 939))
ROOT = "/api/v1/finance/"
EVM, ACCOUNTS = ROOT + "evm/", ROOT + "gaap/accounts"
INTAKE, MAILBOX = ROOT + "inbox/intake/info", ROOT + "inbox/mailbox"
MINE = "?project_id={shared}"
START = datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC)

#: Other case files have rows of their own in these tables, so these are put into a project apart.
TABLES = ["oe_finance_budget"]


def one(connector: str) -> str:
    return f"{ROOT}connectors/{connector}/"


def log(row: str) -> str:
    return f"{ROOT}connectors/logs/{row}/"


def fields(invoice: str) -> str:
    return f"{ROOT}invoices/{invoice}/einvoice/tr"


BASE = {
    ROOT + "evm/": EVM + MINE,
    ACCOUNTS: ACCOUNTS + MINE,
    INTAKE: INTAKE + MINE,
    ROOT + "connectors/logs/{log_id}/": log(LOG),
    ROOT + "connectors/{config_id}/": one(CONNECTOR),
    ROOT + "invoices/{invoice_id}/einvoice/tr": fields(INVOICE),
}


async def seed(world: World) -> None:
    """Nothing: the rows are only there while these cases run."""


async def budget_lines(world: World) -> None:
    """Three lines of the project apart and one of another, as if no case had touched them."""
    foreign = world.projects["foreign"]
    await world.db.execute("DELETE FROM oe_finance_budget WHERE project_id = $1 OR id = ANY($2)", APART, BUDGET_IDS)
    for at, (project, category, amounts) in enumerate(
        (
            (APART, "material", ("1000.00", "1000.00", "200.00", "100.00", "0.00")),
            (APART, "labor", ("300.00", "300.00", "0.00", "250.00", "0.00")),
            (APART, "plant", ("0.00", "0.00", "0.00", "0.00", "50.00")),
            (foreign, "material", ("1.00", "1.00", "0.00", "0.00", "0.00")),
        )
    ):
        names = (
            "original_budget",
            "revised_budget",
            "committed",
            "actual",
            "forecast_final",
        )
        await world.fill(
            "oe_finance_budget",
            id=BUDGET_IDS[at],
            project_id=project,
            wbs_id=WBS if at == 0 else None,
            category=category,
            currency_code="EUR",
            metadata="{}",
            created_at=START + timedelta(minutes=at),
            **{name: Decimal(value) for name, value in zip(names, amounts, strict=True)},
        )


async def as_seeded(world: World) -> None:
    """The budget lines again, and nothing of what `drafted` adds."""
    await undrafted(world)
    await budget_lines(world)


async def more(world: World) -> None:
    """Budget lines, a contact, invoice lines, a captured invoice with its trail and two export batches."""
    foreign = world.projects["foreign"]
    await world.fill(
        "oe_projects_wbs",
        id=WBS,
        project_id=APART,
        code="01",
        name="Rohbau",
        metadata="{}",
    )
    await budget_lines(world)
    await world.fill("oe_contacts_contact", id=CONTACT, company_name=" Bau Müller ", metadata="{}")
    await world.db.execute("UPDATE oe_finance_invoice SET contact_id = $1 WHERE id = $2", CONTACT, INVOICE)
    for at, (project, row_id) in enumerate(((APART, CAPTURE), (foreign, FOREIGN_CAPTURE))):
        await world.fill("oe_finance_captured_invoice", id=row_id, project_id=project)
        await world.fill(
            "oe_activity_log",
            id=ID.format(940 + at),
            entity_type="finance_captured_invoice",
            entity_id=row_id,
            action="created",
            to_status="received",
            metadata=json.dumps({"by": "Ü"}),
        )
        await world.fill(
            "oe_finance_booking_batch",
            id=BATCHES_IDS[at],
            number=9000 + at,
            connector_type="datev",
            period_from=date(2026, 1, 1),
            period_to=date(2026, 1, 31),
            total_amount=Decimal("12.50"),
        )
        await world.fill(
            "oe_finance_booking_batch_item",
            id=ID.format(944 + at),
            batch_id=BATCHES_IDS[at],
            invoice_id=row_id,
        )


ENTITY = ID.format(928)
BOOKS = [ID.format(at) for at in range(900, 928)]


async def books(world: World) -> None:
    """A ledger, withheld retention and payments to suppliers, in amounts that add up on paper.

    EUR ledger: trial balance 2100.01 each side; revenue 500.00, expenses 200.01, result 299.99; assets
    1499.99 = liabilities 200.00 + equity 1299.99; from March on, cash opens at 1000.00, operating 99.99,
    investing -300.00, closing 799.99. One USD posting besides, and nothing converts it.
    """
    postings = (
        ("T1", "2026-01-10", "1000", "3000", "1000.00", "EUR"),
        ("T2", "2026-02-10", "1100", "4000", "500.00", "EUR"),
        ("T3", "2026-02-20", "5000", "2000", "200.00", "EUR"),
        ("T4", "2026-03-05", "1700", "1000", "300.00", "EUR"),
        ("T5", "2026-03-15", "1000", "1100", "100.00", "EUR"),
        ("T6", "2026-03-31T23:00:00", "5100", "1000", "0.01", "EUR"),
        ("T7", "2026-04-01", "1000", "4000", "50.00", "USD"),
    )
    for at, (ref, day, debit, credit, amount, currency) in enumerate(postings):
        for side, (code, column_) in enumerate(((debit, "debit_amount"), (credit, "credit_amount"))):
            await world.fill(
                "oe_finance_ledger",
                id=BOOKS[at * 2 + side],
                project_id=APART,
                transaction_ref=ref,
                account_code=code,
                currency_code=currency,
                posted_at=day,
                **{column_: Decimal(amount)},
            )
    await world.fill(
        "oe_legal_entities_entity",
        id=ENTITY,
        code="W53",
        name="Nord Ü",
        country_code="CA",
        functional_currency="CAD",
        tax_id="99-1",
        metadata="{}",
    )
    await world.db.execute(
        "UPDATE oe_projects_project SET legal_entity_id = $1 WHERE id = $2",
        ENTITY,
        APART,
    )
    await world.db.execute(
        "UPDATE oe_contacts_contact SET vat_number = $1, address = $2::json WHERE id = $3",
        " DE1 ",
        json.dumps({"street": "Weg 1", "zip": "10115", "city": "Berlin"}),
        CONTACT,
    )
    # EUR held 100.00 of 150.00 scheduled (66.67 %), of which 60.00 released; USD 10.00 with no date.
    invoices = (
        (15, "EUR", CONTACT, "100.00"),
        (16, "EUR", CONTACT, "50.00"),
        (17, "USD", None, "0"),
        (18, "CAD", None, "0"),
        (19, "CAD", CONTACT, "0"),
    )
    for at, currency, contact, retention in invoices:
        await world.fill(
            "oe_finance_invoice",
            id=BOOKS[at],
            project_id=APART,
            contact_id=contact,
            currency_code=currency,
            retention_amount=Decimal(retention),
            invoice_direction="payable",
            invoice_number=f"W53-{at}",
            invoice_date="2026-01-05",
            status="approved",
            metadata="{}",
        )
    # EUR paid 200 + 150 - 20 = 330.00 in the period; CAD 500.00 meets the threshold, 499.99 does not.
    payments = (
        (15, "2026-02-01", "200.00", "60.00", "2026-01-10", False),
        (15, "2026-03-01", "150.00", "40.00", "2027-06-30", False),
        (15, "2026-04-01", "20.00", "0", None, True),
        (16, "2025-12-31", "100.00", "0", None, False),
        (17, "2026-05-01", "400.00", "10.00", None, False),
        (18, "2026-05-02", "499.99", "0", None, False),
        (19, "2026-05-03", "500.00", "0", None, False),
    )
    for at, (invoice_at, day, amount, withheld, release, refund) in enumerate(payments):
        await world.fill(
            "oe_finance_payment",
            id=BOOKS[20 + at],
            invoice_id=BOOKS[invoice_at],
            payment_date=day,
            amount=Decimal(amount),
            currency_code="EUR",
            withholding_amount=Decimal(withheld),
            withholding_release_date=release,
            is_refund=refund,
        )


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    await documents(world)
    row = await world.db.fetchrow("SELECT * FROM oe_projects_project WHERE id = $1", APART)
    await world.add("oe_projects_project", **dict(row or {}) | {"id": UNTOUCHED, "name": "untouched"})
    foreign = world.projects["foreign"]
    for at, (project, day, values) in enumerate(
        (
            (
                APART,
                "2026-02-01",
                {
                    "bac": "1000.00",
                    "pv": "400",
                    "spi": "0.95",
                    "metadata": json.dumps({"a": [1.5]}),
                },
            ),
            (APART, "2026-03-01", {"ev": "12.3450"}),
            (APART, "2026-03-01", {"ac": "-7"}),
            (foreign, "2026-04-01", {}),
        )
    ):
        row = {"project_id": project, "snapshot_date": day, "metadata": "{}", **values}
        await world.fill(
            "oe_finance_evm_snapshot",
            id=ID.format(980 + at),
            created_at=START + timedelta(minutes=at),
            **row,
        )
    for at, (project, code, values) in enumerate(
        (
            (APART, "1000", {"is_cash": True, "statement_section": "current_assets"}),
            (None, "0999", {"currency_code": "EUR"}),
            (
                APART,
                "2000",
                {
                    "is_active": False,
                    "account_type": "liability",
                    "parent_id": ID.format(985),
                },
            ),
            (foreign, "3000", {}),
        )
    ):
        row: dict[str, Any] = {
            "project_id": project,
            "account_code": code,
            "name": f"Konto {code} Ü",
            "account_type": "asset",
            "normal_balance": "debit",
            "metadata": "{}",
            **values,
        }
        await world.fill("oe_finance_ledger_account", id=ID.format(985 + at), **row)
    connectors = (
        (
            CONNECTOR,
            APART,
            {
                "credentials": "secret",
                "settings": json.dumps({"url": "x", "n": 2}),
                "is_active": True,
            },
        ),
        (
            BARE_CONNECTOR,
            APART,
            {
                "credentials": "",
                "last_sync_at": "2026-01-01T00:00:00",
                "last_sync_status": "ok",
            },
        ),
        (
            COMPANY_CONNECTOR,
            None,
            {"auto_push_events": json.dumps(["invoice.approved"]), "auto_push": True},
        ),
        (FOREIGN_CONNECTOR, foreign, {}),
    )
    for row_id, project, values in connectors:
        name = f"DATEV {row_id[-2:]}"
        row = {
            "project_id": project,
            "name": name,
            "connector_type": "datev",
            "metadata": "{}",
            **values,
        }
        await world.fill("oe_finance_connector_config", id=row_id, **row)
    logs = (
        (
            LOG,
            APART,
            CONNECTOR,
            {"warnings": json.dumps(["ä"]), "details": json.dumps({"k": {"v": 1}})},
        ),
        (
            BARE_LOG,
            APART,
            BARE_CONNECTOR,
            {"is_dry_run": True, "finished_at": "2026-01-02T00:00:00"},
        ),
        (FOREIGN_LOG, foreign, FOREIGN_CONNECTOR, {}),
    )
    for row_id, project, config, values in logs:
        row = {
            "connector_config_id": config,
            "project_id": project,
            "direction": "push",
            "trigger": "manual",
            "status": "succeeded",
            "started_at": "2026-01-01T00:00:00",
            "records_out": 3,
            **values,
        }
        await world.fill("oe_finance_sync_log", id=row_id, **row)
    await world.fill(
        "oe_finance_invoice_mailbox",
        project_id=APART,
        enabled=True,
        host="mail.example.test",
        username="scan",
        password_encrypted="secret",
        intake_address="scan@example.test",
        folder="INBOX",
    )
    await world.fill(
        "oe_finance_invoice_mailbox",
        project_id=foreign,
        intake_address="other@example.test",
        folder="INBOX",
    )
    invoices = (
        (INVOICE, APART, {"metadata": json.dumps({"einvoice": {"de": {}}})}),
        (CLAIMED, APART, {"source_claim_id": CLAIM}),
        (
            WITH_BLOCK,
            APART,
            {"metadata": json.dumps({"einvoice": {"tr": {"profile_id": "temelfatura"}}})},
        ),
        (FOREIGN_INVOICE, foreign, {}),
    )
    for at, (row_id, project, values) in enumerate(invoices):
        row = {
            "project_id": project,
            "invoice_direction": "receivable",
            "invoice_number": f"W49-{at}",
            "invoice_date": "2026-01-05",
            "status": "draft",
            "metadata": "{}",
            **values,
        }
        await world.fill("oe_finance_invoice", id=row_id, **row)
    await world.fill(
        "oe_finance_invoice_item",
        id=ID.format(990),
        invoice_id=INVOICE,
        description="Beton",
        sort_order=0,
    )
    await more(world)
    await books(world)
    await commitments(world)
    await payment_runs(world)


ORDER, ORDER_LINES, AGREEMENT, FIRM_OF, VARIED = (
    ID.format(870),
    (ID.format(871), ID.format(872)),
    *(ID.format(at) for at in range(873, 876)),
)


async def commitments(world: World) -> None:
    """An order and an agreement that some of the invoices bill, with one change order over both."""
    await world.fill(
        "oe_procurement_po",
        id=ORDER,
        project_id=APART,
        po_number="PO-W53",
        vendor_contact_id=CONTACT,
        currency_code="EUR",
        amount_subtotal="1000.00",
        status="issued",
        retention_percent=Decimal("5.00"),
    )
    for at, (line, amount) in enumerate(zip(ORDER_LINES, ("300.00", "0"), strict=True)):
        await world.fill("oe_procurement_po_item", id=line, po_id=ORDER, amount=amount, sort_order=at)
    await world.fill("oe_subcontractors_subcontractor", id=FIRM_OF, contact_id=CONTACT)
    await world.fill(
        "oe_subcontractors_agreement",
        id=AGREEMENT,
        project_id=APART,
        subcontractor_id=FIRM_OF,
        title="Roof",
        currency="EUR",
        total_value=Decimal("500.00"),
        status="active",
    )
    await world.fill(
        "oe_changeorders_order",
        id=VARIED,
        project_id=APART,
        status="approved",
        currency="EUR",
        cost_impact=Decimal("75.00"),
        commitment_allocations=json.dumps(
            [
                {"kind": "purchase_order", "id": ORDER, "amount": "50.00"},
                {"kind": "subcontract", "id": AGREEMENT, "amount": "25.00"},
            ]
        ),
    )
    for column_, value, at in (
        ("purchase_order_id", ORDER, 15),
        ("subcontract_agreement_id", AGREEMENT, 16),
    ):
        await world.db.execute(
            f"UPDATE oe_finance_invoice SET {column_} = $1 WHERE id = $2",
            value,
            BOOKS[at],
        )
    for at, metadata in (
        (18, {"po_id": ORDER}),
        (19, {"po_id": ORDER, "einvoice": {"type_code": "381"}}),
    ):
        await world.db.execute(
            "UPDATE oe_finance_invoice SET metadata = $1::json WHERE id = $2",
            json.dumps(metadata),
            BOOKS[at],
        )
    await world.fill(
        "oe_finance_invoice_item",
        invoice_id=BOOKS[15],
        po_line_id=ORDER_LINES[0],
        amount=Decimal("100.00"),
    )


async def leave(world: World) -> None:
    await uninboxed(world)
    for table, id in (
        ("oe_changeorders_order", VARIED),
        ("oe_subcontractors_agreement", AGREEMENT),
        ("oe_subcontractors_subcontractor", FIRM_OF),
        ("oe_procurement_po_item", ORDER_LINES[0]),
        ("oe_procurement_po_item", ORDER_LINES[1]),
        ("oe_procurement_po", ORDER),
    ):
        await world.db.execute(f"DELETE FROM {table} WHERE id = $1", id)
    await world.db.execute(
        "DELETE FROM oe_finance_payment_run WHERE id = ANY($1)",
        [ID.format(at) for at in range(880, 884)],
    )
    await world.db.execute("DELETE FROM oe_finance_ledger WHERE id = ANY($1)", BOOKS)
    await world.db.execute("DELETE FROM oe_finance_payment WHERE id = ANY($1)", BOOKS)
    await world.db.execute("DELETE FROM oe_finance_invoice WHERE id = ANY($1)", BOOKS)
    await world.db.execute(
        "DELETE FROM oe_finance_booking_batch_item WHERE batch_id = ANY($1)",
        BATCHES_IDS,
    )
    await world.db.execute("DELETE FROM oe_finance_booking_batch WHERE id = ANY($1)", BATCHES_IDS)
    await world.db.execute(
        "DELETE FROM oe_finance_captured_invoice WHERE id = ANY($1)",
        [CAPTURE, FOREIGN_CAPTURE],
    )
    await world.db.execute(
        "DELETE FROM oe_activity_log WHERE entity_id = ANY($1)",
        [CAPTURE, FOREIGN_CAPTURE],
    )
    await world.db.execute("DELETE FROM oe_finance_budget WHERE id = ANY($1)", BUDGET_IDS)
    await world.db.execute("DELETE FROM oe_projects_wbs WHERE id = $1", WBS)
    await world.db.execute("DELETE FROM oe_contacts_contact WHERE id = $1", CONTACT)
    ours = [ID.format(at) for at in range(950, 999)]
    for table in (
        "oe_finance_invoice_item",
        "oe_finance_invoice",
        "oe_finance_invoice_mailbox",
        "oe_finance_sync_log",
        "oe_finance_connector_config",
        "oe_finance_ledger_account",
        "oe_finance_evm_snapshot",
    ):
        await world.db.execute(
            f"DELETE FROM {table} WHERE id = ANY($1) OR {column(table)} = ANY($2)",
            ours,
            ours,
        )
    await world.db.execute(
        "DELETE FROM oe_finance_invoice_mailbox WHERE project_id = $1",
        world.projects["foreign"],
    )
    await world.clear_apart(APART)
    await world.db.execute("DELETE FROM oe_projects_project WHERE id = $1", UNTOUCHED)
    await world.db.execute("DELETE FROM oe_legal_entities_entity WHERE id = $1", ENTITY)


def column(table: str) -> str:
    return "invoice_id" if table == "oe_finance_invoice_item" else "id"


def total(wanted: int):  # noqa: ANN201
    return lambda body: body["total"] == wanted


EMPTY: list[Case] = []

CASES = [
    Case("snapshots of a project", EVM + MINE, check=total(3)),
    Case("snapshots of all my projects", EVM),
    Case("snapshots of all projects", EVM, who="admin"),
    Case("snapshots, somebody outside", EVM, who="stranger"),
    Case("snapshots of a project of others", EVM + MINE, who="stranger", expect=404),
    Case(
        "snapshots, a project id that is none",
        EVM + "?project_id=nothing",
        expect=422,
        by="python",
    ),
    Case(
        "accounts of a project",
        ACCOUNTS + MINE,
        check=lambda b: b["items"][0]["account_code"] == "0999",
    ),
    Case("accounts in use", ACCOUNTS + MINE + "&active_only=true"),
    Case(
        "accounts of one type",
        ACCOUNTS + MINE + "&account_type=liability",
        check=total(1),
    ),
    Case(
        "accounts of a type that is empty text",
        ACCOUNTS + MINE + "&account_type=",
        check=total(0),
    ),
    Case("accounts of every project", ACCOUNTS, who="admin"),
    Case("accounts of every project, not for me", ACCOUNTS, expect=400, by="python"),
    Case("accounts of a project of others", ACCOUNTS + MINE, who="stranger", expect=404),
    Case("a connector", one(CONNECTOR), check=lambda b: b["has_credentials"] is True),
    Case(
        "a connector without credentials",
        one(BARE_CONNECTOR),
        check=lambda b: b["has_credentials"] is False,
    ),
    Case(
        "a connector of the company",
        one(COMPANY_CONNECTOR),
        check=lambda b: b["project_id"] is None,
    ),
    Case("a connector of others", one(FOREIGN_CONNECTOR), who="stranger", expect=404),
    Case("a connector, unknown", one(UNKNOWN), expect=404, by="python"),
    Case("a sync log", log(LOG), check=lambda b: b["warnings"] == ["ä"]),
    Case("a dry run", log(BARE_LOG), check=lambda b: b["is_dry_run"] is True),
    Case("a sync log of others", log(FOREIGN_LOG), who="stranger", expect=404),
    Case("a sync log, unknown", log(UNKNOWN), expect=404, by="python"),
    Case(
        "the scan address",
        INTAKE + MINE,
        check=lambda b: b["address"] == "scan@example.test",
    ),
    Case(
        "the scan address of a project of others",
        INTAKE + MINE,
        who="stranger",
        expect=404,
    ),
    Case("the scan address of the server", INTAKE, by="python"),
    Case(
        "the mailbox",
        MAILBOX + MINE,
        who="manager",
        check=lambda b: b["has_password"] is True,
    ),
    Case(
        "the mailbox, none saved",
        MAILBOX + "?project_id={mine}",
        who="admin",
        check=lambda b: b["port"] == 993,
    ),
    Case("the mailbox of a project of others", MAILBOX + MINE, who="stranger", expect=404),
    Case("the mailbox, no project", MAILBOX, who="lead", expect=422, by="python"),
    Case("Turkish fields", fields(INVOICE), check=lambda b: len(b["line_ids"]) == 1),
    Case(
        "Turkish fields of a claim",
        fields(CLAIMED),
        check=lambda b: b["tax_source"]["source_kind"] == "progress_claim",
    ),
    Case("Turkish fields with a stored block", fields(WITH_BLOCK), by="python"),
    Case(
        "Turkish fields of an invoice of others",
        fields(FOREIGN_INVOICE),
        who="stranger",
        expect=404,
    ),
    Case("Turkish fields, unknown invoice", fields(UNKNOWN), expect=404, by="python"),
]

# Writes.

SYNC, CONNECTORS, LEDGER = "oe_finance_sync_log", "oe_finance_connector_config", "oe_finance_ledger_account"
ACCOUNT, COMPANY_ACCOUNT = f"{ACCOUNTS}/{ID.format(985)}", f"{ACCOUNTS}/{ID.format(986)}"
CHANGED = {f"UPDATE {LEDGER}": 1}
BODY = {"PATCH /api/v1/finance/gaap/accounts/{account_id}": {"name": "Kasse"}}
#: An administrator or a manager, who may both change connectors and accounts.
KEEPER = "admin"


def drop(name: str, connector: str, expect: int = 204, leaves: dict | None = None, **how: Any) -> Case:
    how = {"who": KEEPER, **how}
    return Case(name, one(connector), method="DELETE", expect=expect, leaves=leaves or {}, **how)


def keep(name: str, body: dict[str, Any], path: str = ACCOUNT, leaves: dict | None = None, **how: Any) -> Case:
    how = {"who": KEEPER, "expect": 200, **how}
    return Case(name, path, method="PATCH", body=body, leaves=CHANGED if leaves is None else leaves, **how)


GONE = {f"DELETE {CONNECTORS}": 1, f"DELETE {SYNC}": 1}

CASES += [
    drop("a connector removed with its log", CONNECTOR, leaves=GONE),
    drop("a connector of the company removed", COMPANY_CONNECTOR, leaves={f"DELETE {CONNECTORS}": 1}),
    drop("a connector removed twice", CONNECTOR, leaves=GONE, again=404),
    drop("a connector of others removed", FOREIGN_CONNECTOR, 404, who="manager"),
    drop("an unknown connector removed", UNKNOWN, 404, by="python"),
    keep("an account renamed", {"name": " Kasse Ü "}, check=lambda b: b["name"] == "Kasse Ü"),
    keep(
        "every field of an account",
        {
            "name": "Bank",
            "statement_section": "cash",
            "is_cash": False,
            "is_active": False,
            "currency_code": "CHF",
            "parent_id": ID.format(986),
            "metadata": {"z": 1, "a": [True, None, "ü"]},
        },
    ),
    keep("an account without section or parent", {"statement_section": None, "parent_id": None}),
    keep("an account set as it is", {"is_cash": True}),
    keep("an account set to nothing", {}, leaves={}),
    keep("an account of the company", {"name": "Firma"}, COMPANY_ACCOUNT),
    keep("an account changed twice", {"name": "x"}, leaves=dict.fromkeys(CHANGED, 2), again=200),
    keep("an account changed at once", {"name": "y"}, together=2),
    keep("an account code is not changed", {"account_code": "1"}, leaves={}),
    keep(
        "an account of the company, not for me",
        {"name": "x"},
        COMPANY_ACCOUNT,
        {},
        who="manager",
        expect=400,
        by="python",
    ),
    keep("an account of others", {"name": "x"}, f"{ACCOUNTS}/{ID.format(988)}", {}, who="manager", expect=404),
    keep("an unknown account", {"name": "x"}, f"{ACCOUNTS}/{UNKNOWN}", {}, expect=404, by="python"),
    keep("an account without its name", {"name": None}, leaves={}, expect=0, by="python"),
    keep("an account with a blank name", {"name": "  "}, leaves={}, expect=422, by="python"),
]

BUDGETS = ROOT + "budgets/"
CONNECTORS, BATCH_LIST = ROOT + "connectors/", ROOT + "booking-exports/"


def budget(at: int) -> str:
    return f"{ROOT}budgets/{BUDGET_IDS[at]}"


def invoice(row: str) -> str:
    return f"{ROOT}{row}"


def claim(row: str) -> str:
    return f"{ROOT}claims/{row}/receivable-invoice/"


def history(config: str) -> str:
    return f"{ROOT}connectors/{config}/logs/"


def trail(capture: str) -> str:
    return f"{ROOT}inbox/{capture}/audit"


BASE |= {
    f"GET {BUDGETS}": BUDGETS + MINE,
    ROOT + "budgets/{budget_id}": budget(1),
    ROOT + "{invoice_id}": invoice(INVOICE),
    ROOT + "claims/{claim_id}/receivable-invoice/": claim(CLAIM),
    CONNECTORS: CONNECTORS + MINE,
    ROOT + "connectors/{config_id}/logs/": history(CONNECTOR),
    ROOT + "inbox/{capture_id}/audit": trail(CAPTURE),
}


def change(name: str, at: int, body: Any, **more_: Any) -> Case:
    more_.setdefault("before", as_seeded)
    return Case(name, budget(at), method="PATCH", body=body, **more_)


CASES += [
    Case("budget lines of a project", BUDGETS + MINE, before=as_seeded, check=total(3)),
    Case(
        "budget lines of one category",
        BUDGETS + MINE + "&category=labor",
        before=as_seeded,
        check=total(1),
    ),
    Case("budget lines of all my projects", BUDGETS),
    Case("budget lines of all projects", BUDGETS, who="admin"),
    Case("budget lines, somebody outside", BUDGETS, who="stranger"),
    Case(
        "budget lines of a project of others",
        BUDGETS + MINE,
        who="stranger",
        expect=404,
    ),
    change(
        "a budget line, the committed sum",
        1,
        {"committed": "10.5"},
        check=lambda b: b["committed"] == "10.50",
    ),
    change("a budget line, category and node", 1, {"category": " site ", "wbs_id": None}),
    change("a budget line, three places", 1, {"actual": "1.005"}, by="python"),
    change("a budget line, a negative sum", 1, {"actual": "-1"}, expect=422, by="python"),
    change("a budget line, the metadata", 1, {"metadata": {"a": 1}}, by="python"),
    change(
        "a budget line, the category of another",
        0,
        {"category": "labor", "wbs_id": None},
    ),
    change("a budget line, nothing sent", 1, {}, by="python"),
    change("a budget line of others", 3, {"actual": "2"}, who="stranger", expect=404),
    change("a budget line, a viewer", 1, {"actual": "2"}, who="viewer", expect=403),
    Case(
        "an invoice",
        invoice(INVOICE),
        check=lambda b: b["counterparty_name"] == "Bau Müller",
    ),
    Case(
        "an invoice without lines",
        invoice(WITH_BLOCK),
        check=lambda b: b["line_items"] == [],
    ),
    Case("an invoice of others", invoice(FOREIGN_INVOICE), who="stranger", expect=404),
    Case("an invoice, unknown", invoice(UNKNOWN), expect=404, by="python"),
    Case("the invoice of a claim", claim(CLAIM), check=lambda b: b["id"] == CLAIMED),
    Case("the invoice of a claim of others", claim(CLAIM), who="stranger", expect=404),
    Case("the invoice of no claim", claim(UNKNOWN), expect=404, by="python"),
    Case("connectors of a project", CONNECTORS + MINE, check=total(3)),
    Case("connectors of every project", CONNECTORS, who="admin"),
    Case(
        "connectors of a project of others",
        CONNECTORS + MINE,
        who="stranger",
        expect=404,
    ),
    Case("sync history", history(CONNECTOR), check=total(1)),
    Case(
        "sync history, a page past the end",
        history(CONNECTOR) + "?offset=5&limit=1",
        check=total(1),
    ),
    Case("sync history of others", history(FOREIGN_CONNECTOR), who="stranger", expect=404),
    Case("sync history, unknown", history(UNKNOWN), expect=404, by="python"),
    Case("the trail", trail(CAPTURE), check=total(1)),
    Case("the trail of others", trail(FOREIGN_CAPTURE), who="stranger", expect=404),
    Case("the trail, unknown", trail(UNKNOWN), expect=404, by="python"),
    Case("export batches", BATCH_LIST),
    Case("export batches, one a page", BATCH_LIST + "?limit=1&offset=1"),
    Case("export batches of all", BATCH_LIST, who="admin"),
    Case("export batches, somebody outside", BATCH_LIST, who="stranger"),
]


GAAP = ROOT + "gaap/"
TRIAL, INCOME = GAAP + "trial-balance", GAAP + "statements/income"
SHEET, FLOW = GAAP + "statements/balance-sheet", GAAP + "statements/cash-flow"
HELD, PAYEES = ROOT + "retention-ledger/", ROOT + "payee-totals/"
EUR = MINE + "&currency_code=EUR"
NOBODY = "?project_id={mine}"
PERIOD = f"?legal_entity_id={ENTITY}&date_from=2026-01-01&date_to=2026-08-31"

BASE |= {
    TRIAL: TRIAL + EUR,
    INCOME: INCOME + EUR,
    SHEET: SHEET + EUR,
    FLOW: FLOW + EUR,
    HELD: HELD + MINE,
    PAYEES: PAYEES + PERIOD,
}


def says(**wanted: Any):  # noqa: ANN201
    return lambda body: all(body[key] == value for key, value in wanted.items())


def currency_of(rows: str, currency: str, **wanted: Any):  # noqa: ANN201
    return lambda body: any(says(currency_code=currency, **wanted)(row) for row in body[rows])


CASES += [
    Case(
        "trial balance",
        TRIAL + EUR,
        check=says(total_debits="2100.01", total_credits="2100.01", is_balanced=True),
    ),
    Case(
        "trial balance up to a day",
        TRIAL + EUR + "&date_to=2026-03-31",
        check=says(total_debits="2100.01"),
    ),
    Case(
        "trial balance from a day",
        TRIAL + EUR + "&date_from=2026-03-01",
        check=says(total_debits="400.01"),
    ),
    Case(
        "trial balance of an empty project",
        TRIAL + NOBODY,
        who="admin",
        check=says(rows=[], total_debits="0.00"),
    ),
    Case("trial balance across currencies", TRIAL + MINE, expect=500, by="python"),
    Case("trial balance of all projects", TRIAL + "?currency_code=EUR", who="admin"),
    Case("trial balance of no project, not for me", TRIAL, expect=400, by="python"),
    Case("trial balance of others", TRIAL + EUR, who="stranger", expect=404),
    Case(
        "income statement",
        INCOME + EUR,
        check=says(total_revenue="500.00", total_expenses="200.01", net_income="299.99"),
    ),
    Case(
        "income statement of an empty project",
        INCOME + NOBODY,
        who="admin",
        check=says(net_income="0.00"),
    ),
    Case("income statement of others", INCOME + EUR, who="stranger", expect=404),
    Case(
        "balance sheet",
        SHEET + EUR,
        check=says(
            total_assets="1499.99",
            total_liabilities="200.00",
            total_equity="1299.99",
            is_balanced=True,
        ),
    ),
    Case(
        "balance sheet as of a day",
        SHEET + EUR + "&as_of=2026-01-31",
        check=says(total_assets="1000.00"),
    ),
    Case(
        "balance sheet of an empty project",
        SHEET + NOBODY,
        who="admin",
        check=says(equity_lines=[]),
    ),
    Case("balance sheet of others", SHEET + EUR, who="stranger", expect=404),
    Case(
        "cash flow",
        FLOW + EUR + "&date_from=2026-03-01",
        check=says(
            opening_cash="1000.00",
            operating="99.99",
            investing="-300.00",
            closing_cash="799.99",
        ),
    ),
    Case(
        "cash flow of everything",
        FLOW + EUR,
        check=says(financing="1000.00", opening_cash="0.00"),
    ),
    Case("cash flow across currencies", FLOW + MINE, by="python"),
    Case(
        "cash flow of an empty project",
        FLOW + NOBODY,
        who="admin",
        check=says(net_change="0.00", currency=""),
    ),
    Case("cash flow of others", FLOW + EUR, who="stranger", expect=404),
    Case(
        "retention, two currencies",
        HELD + MINE + "&as_of=2026-12-31",
        check=currency_of(
            "totals",
            "EUR",
            scheduled="150.00",
            held_to_date="100.00",
            outstanding="40.00",
            held_vs_scheduled_pct="66.67",
        ),
    ),
    Case(
        "retention with nothing scheduled",
        HELD + MINE,
        check=currency_of(
            "totals",
            "USD",
            held_to_date="10.00",
            released_pct="0.00",
            held_vs_scheduled_pct=None,
        ),
    ),
    Case(
        "retention before any release",
        HELD + MINE + "&as_of=2025-01-01",
        check=currency_of("totals", "EUR", released_to_date="0.00", outstanding="100.00"),
    ),
    Case(
        "retention of an empty project",
        HELD + f"?project_id={UNTOUCHED}",
        who="admin",
        check=says(groups=[], totals=[]),
    ),
    Case("retention of others", HELD + MINE, who="stranger", expect=404),
    Case(
        "payees, two currencies and a threshold",
        PAYEES + PERIOD,
        before=as_seeded,
        check=lambda b: (
            [(i["currency_code"], i["total"], i["below_threshold"]) for i in b["items"]]
            == [
                ("CAD", "500.00", False),
                ("CAD", "499.99", True),
                ("EUR", "330.00", False),
                ("USD", "400.00", False),
            ]
            and b["payee_return"]["due_on"] == "2027-02-28"
        ),
    ),
    Case(
        "payees of a period without payments",
        PAYEES + f"?legal_entity_id={ENTITY}&date_from=2020-01-01&date_to=2020-12-31",
        check=says(items=[], reportable_count=0),
    ),
    Case(
        "payees, somebody outside",
        PAYEES + PERIOD,
        who="stranger",
        check=says(items=[]),
    ),
    Case("payees for the administrator", PAYEES + PERIOD, who="admin"),
    Case(
        "payees of no entity",
        PAYEES + PERIOD.replace(ENTITY, UNKNOWN),
        expect=404,
        by="python",
    ),
    Case(
        "payees, days the wrong way",
        PAYEES + PERIOD.replace("2026-01-01", "2027-01-01"),
        expect=422,
        by="python",
    ),
    Case("payees as a sheet", PAYEES + PERIOD + "&format=csv", by="python"),
]


LIST, ALIAS, PAID = ROOT, ROOT + "invoices/", ROOT + "payments/"
SEEDED = ACCOUNTS + "/seed-defaults"
JOURNAL = GAAP + "journal-entries"
REVERSE = JOURNAL + "/{transaction_ref}/reverse"
SNAP = EVM + "snapshot/"

BASE |= {
    f"GET {LIST}": LIST + MINE,
    ALIAS: ALIAS + MINE,
    PAID: PAID + MINE,
    SEEDED: SEEDED + "?project_id={own}",
    REVERSE: JOURNAL + "/T1/reverse" + MINE,
}


def currencies(body: Any) -> set[str]:
    return {row["currency_code"] for row in body["items"]}


def listed(name: str, path: str, **how: Any) -> Case:
    return Case(f"invoice list, {name}", path, unordered=True, **how)


CASES += [
    listed(
        "of a project",
        LIST + MINE,
        check=lambda b: {"EUR", "CAD", "USD"} <= currencies(b),
    ),
    listed(
        "under its other path",
        ALIAS + MINE,
        check=lambda b: b["total"] == len(b["items"]),
    ),
    listed("payables", LIST + MINE + "&direction=payable&status=approved", before=as_seeded, check=total(5)),
    listed("of one category", LIST + MINE + "&category=labor", expect=422, by="python"),
    listed("of no such status", LIST + MINE + "&status=nothing", check=total(0)),
    listed(
        "a page past the end",
        LIST + MINE + "&offset=500&limit=1",
        check=lambda b: b["items"] == [],
    ),
    listed("of all my projects", LIST),
    listed("of all projects", LIST + "?limit=100", who="admin"),
    listed("of one legal entity", LIST + f"?legal_entity_id={ENTITY}"),
    listed(
        "of an entity without this project",
        LIST + MINE + f"&legal_entity_id={UNKNOWN}",
        check=total(0),
    ),
    listed("somebody outside", LIST, who="stranger"),
    listed("of a project of others", LIST + MINE, who="stranger", expect=404),
    listed("too long a page", LIST + "?limit=101", expect=422, by="python"),
    Case("payments of a project", PAID + MINE, before=as_seeded, unordered=True, check=total(7)),
    Case(
        "payments of an invoice",
        PAID + f"?invoice_id={BOOKS[15]}",
        unordered=True,
        check=total(3),
    ),
    Case(
        "payments of an invoice in another project",
        PAID + f"?invoice_id={BOOKS[15]}&project_id={{mine}}",
        who="admin",
        check=total(0),
    ),
    Case(
        "payments, a page",
        PAID + MINE + "&limit=2&offset=6",
        before=as_seeded,
        unordered=True,
        check=total(7),
    ),
    Case("payments of others", PAID + MINE, who="stranger", expect=404),
    Case(
        "payments of an unknown invoice",
        PAID + f"?invoice_id={UNKNOWN}",
        expect=404,
        by="python",
    ),
    Case("payments of nothing named", PAID, expect=400, by="python"),
]


NEW_ACCOUNT = {
    "project_id": "{shared}",
    "account_code": " 6100 ",
    "name": "Büro",
    "account_type": "expense",
}
FULL_ACCOUNT = NEW_ACCOUNT | {
    "normal_balance": "debit",
    "statement_section": "operating_expense",
    "is_cash": False,
    "is_active": False,
    "currency_code": "CHF",
    "metadata": {"b": "neu", "c": [1, 2.5]},
}


def post(
    name: str,
    path: str,
    body: Any,
    table: str,
    rows: int = 1,
    expect: int = 201,
    **how: Any,
) -> Case:
    leaves = {f"INSERT {table}": rows} if expect in (200, 201) and rows else {}
    how.setdefault("who", "manager")
    return Case(name, path, method="POST", body=body, expect=expect, **{"leaves": leaves, **how})


def account(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    return post(
        f"account: {name}",
        ACCOUNTS,
        body,
        "oe_finance_ledger_account",
        expect=expect,
        **how,
    )


def chart(name: str, path: str, rows: int = 37, expect: int = 200, **how: Any) -> Case:
    how.setdefault("who", "admin")
    return post(f"chart: {name}", path, None, "oe_finance_ledger_account", rows, expect, **how)


def leg(code: str, debit: str = "0", credit: str = "0", **more_: Any) -> dict[str, Any]:
    return {"account_code": code, "debit": debit, "credit": credit, **more_}


def entry(ref: str, lines: list[dict[str, Any]], **more_: Any) -> dict[str, Any]:
    return {"project_id": "{shared}", "transaction_ref": ref, "lines": lines, **more_}


def journal(name: str, body: Any, rows: int = 2, expect: int = 201, **how: Any) -> Case:
    return post(f"journal: {name}", JOURNAL, body, "oe_finance_ledger", rows, expect, **how)


def reverse(name: str, ref: str, rows: int = 2, expect: int = 201, **how: Any) -> Case:
    path = f"{JOURNAL}/{ref}/reverse{MINE}"
    return post(f"reversal: {name}", path, None, "oe_finance_ledger", rows, expect, **how)


def in_currency(code: str):  # noqa: ANN201
    async def change_it(world: World) -> None:
        await world.db.execute("UPDATE oe_projects_project SET currency = $1 WHERE id = $2", code, APART)

    return change_it


def snapshot(
    name: str,
    figures: dict[str, Any],
    currency: str = "EUR",
    expect: int = 201,
    **how: Any,
) -> Case:
    body = {"project_id": "{shared}", "snapshot_date": "2026-03-01", **figures}
    how.setdefault("before", in_currency(currency))
    how.setdefault("who", "ann")
    return post(f"snapshot: {name}", SNAP, body, "oe_finance_evm_snapshot", expect=expect, **how)


BALANCED = [leg("5010", "100.10", description="Löhne"), leg("2100", credit="100.1")]
THREE = [leg("5010", "0.01"), leg("5020", "2"), leg("1010", credit="2.01")]
FIGURES = {"bac": "1000.00", "pv": "400", "ev": "300.5", "ac": "333.33"}

CASES += [
    account("every field", FULL_ACCOUNT),
    account("defaults", NEW_ACCOUNT, again=409),
    account("at once", NEW_ACCOUNT, together=3, statuses=(201, 409)),
    account("a code of the workspace again", NEW_ACCOUNT | {"account_code": "0999"}),
    account(
        "of the workspace",
        {**NEW_ACCOUNT, "project_id": None, "account_code": "7777"},
        who="admin",
    ),
    account(
        "of the workspace, not for me",
        {**NEW_ACCOUNT, "project_id": None},
        400,
        by="python",
    ),
    account("a code taken", NEW_ACCOUNT | {"account_code": "1000"}, 409, by="python"),
    account(
        "the wrong normal balance",
        NEW_ACCOUNT | {"normal_balance": "credit"},
        400,
        by="python",
    ),
    account("no such type", NEW_ACCOUNT | {"account_type": "other"}, 422, by="python"),
    account("an editor", NEW_ACCOUNT, 403, who="ann"),
    account("somebody outside", NEW_ACCOUNT, 404, who="stranger"),
    chart("an empty project", SEEDED + NOBODY, again=200),
    chart("at once", SEEDED + NOBODY, together=3, statuses=(200, 409, 500)),
    chart("a project that has accounts", SEEDED + MINE, rows=0),
    chart("the workspace", SEEDED, rows=0, by="python", leaves=None),
    chart("an editor", SEEDED + MINE, rows=0, expect=403, who="ann"),
    chart("somebody outside", SEEDED + MINE, rows=0, expect=404, who="stranger"),
    journal(
        "an amount ending in a point",
        entry("JE-DOT", [leg("5010", "5."), leg("2100", credit="5")]),
        by="python",
    ),
    journal(
        "in euros",
        entry(
            "J-1",
            BALANCED,
            currency_code="EUR",
            description="März",
            posted_at="2026-03-01",
        ),
    ),
    journal(
        "in yen",
        entry(
            "J-2",
            [leg("5010", "1000"), leg("2100", credit="1000")],
            currency_code="JPY",
        ),
    ),
    journal(
        "three lines",
        entry("J-3", THREE, currency_code="KWD", source_type="claim", source_id="7"),
        3,
    ),
    journal("twice", entry("J-4", BALANCED), again=201),
    journal("at once", entry("J-5", BALANCED, idempotency_key="k-5"), together=3),
    journal(
        "unbalanced",
        entry("J-6", [leg("5010", "1"), leg("2100", credit="2")]),
        0,
        400,
        by="python",
    ),
    journal(
        "both sides",
        entry("J-7", [leg("5010", "1", "1"), leg("2100")]),
        0,
        400,
        by="python",
    ),
    journal(
        "an unknown account",
        entry("J-8", [leg("9999", "1"), leg("2100", credit="1")]),
        0,
        400,
        by="python",
    ),
    journal(
        "an inactive account",
        entry("J-9", [leg("2000", "1"), leg("2100", credit="1")]),
        0,
        400,
        by="python",
    ),
    journal(
        "three places",
        entry("J-10", [leg("5010", "1.005"), leg("2100", credit="1.005")]),
        0,
        400,
        by="python",
    ),
    journal("one line", entry("J-11", [leg("5010", "1")]), 0, 422, by="python"),
    journal("a manager's right", entry("J-12", BALANCED), 0, 403, who="ann"),
    journal("somebody outside", entry("J-13", BALANCED), 0, 404, who="stranger"),
    reverse("an entry", "T1", again=201),
    # Those that come second are answered by Python with the entry that is there.
    reverse("at once", "T2", together=3, statuses=(201,)),
    reverse("in dollars", "T7"),
    reverse("unknown", "T99", 0, 404, by="python"),
    reverse("an editor", "T1", 0, 403, who="ann"),
    reverse("somebody outside", "T1", 0, 404, who="stranger"),
    snapshot("euros", FIGURES, check=says(sv="-99.5", spi="0.7512")),
    snapshot("yen", FIGURES, "JPY", check=lambda b: "." not in b["eac"] + b["vac"] + b["etc"]),
    snapshot("dinars", FIGURES, "KWD", check=lambda b: len(b["eac"].split(".")[1]) == 3),
    snapshot(
        "nothing earned",
        {"bac": "100", "pv": "50", "ac": "120"},
        check=says(cpi="0.0000", etc="100.00"),
    ),
    snapshot(
        "budget used up",
        {"bac": "100", "ev": "40", "ac": "100"},
        check=says(tcpi="inf"),
    ),
    snapshot("all done", {"bac": "100", "ev": "100", "ac": "100"}, check=says(tcpi="0")),
    snapshot(
        "twice",
        FIGURES | {"metadata": {"source": "manual"}},
        again=201,
        leaves={"INSERT oe_finance_evm_snapshot": 2},
    ),
    snapshot("from the schedule", FIGURES | {"metadata": {"source": "schedule_progress"}}),
    snapshot("from the budgets", {}, by="python"),
    snapshot("a negative figure", {"bac": "-1"}, expect=422, by="python"),
    snapshot("somebody outside", FIGURES, expect=404, who="stranger"),
    snapshot("a viewer", FIGURES, expect=403, who="viewer"),
]


RUNS = ROOT + "payment-runs/"
RUN_IDS = [ID.format(at) for at in range(880, 884)]

BASE |= {RUNS + "{run_id}": RUNS + RUN_IDS[0]}


async def payment_runs(world: World) -> None:
    """A paid run in two currencies' invoices, a draft, an empty one of ann's and one of another project."""
    for table in ("oe_finance_payment_run_item", "oe_finance_payment_run"):
        await world.db.execute(f"DELETE FROM {table} WHERE id = ANY($1)", [*RUN_IDS, *BOOKS])
    runs = (
        ("executed", "EUR", APART),
        ("draft", "CAD", APART),
        ("cancelled", "JPY", None),
        ("executed", "EUR", world.projects["foreign"]),
    )
    for at, (status, currency, project) in enumerate(runs):
        await world.fill(
            "oe_finance_payment_run",
            id=RUN_IDS[at],
            run_number=f"PAY-W9{at}",
            currency_code=currency,
            payment_date="2026-05-01",
            due_by="2026-05-31",
            status=status,
            created_by=world.people["ann"],
            created_at=START + timedelta(minutes=at),
            metadata="{}",
        )
        for line, amount in enumerate(("200.10", "0.05") if project else ()):
            await world.fill(
                "oe_finance_payment_run_item",
                id=BOOKS[at * 2 + line],
                run_id=RUN_IDS[at],
                invoice_id=BOOKS[15 + line],
                project_id=project,
                contact_id=CONTACT,
                amount=Decimal(amount),
                open_at_proposal=Decimal(amount),
            )


def run_case(name: str, path: str, **how: Any) -> Case:
    how.setdefault("unordered", True)
    return Case(f"payment runs: {name}", path, before=payment_runs, **how)


CASES += [
    run_case(
        "all of mine",
        RUNS,
        check=lambda b: {r["total"] for r in b["items"]} >= {"200.15", "0.00"},
    ),
    run_case("of one status", RUNS + "?status=executed"),
    run_case("of one entity", RUNS + f"?legal_entity_id={UNKNOWN}", check=total(0)),
    run_case("for the administrator", RUNS, who="admin"),
    run_case("somebody outside", RUNS, who="stranger", check=total(0)),
    run_case("no such status", RUNS + "?status=paid", expect=422, by="python"),
    run_case(
        "a paid one",
        RUNS + RUN_IDS[0],
        check=says(total="200.15", item_count=2, issues=[]),
    ),
    run_case("an empty one", RUNS + RUN_IDS[2], check=says(total="0.00", items=[])),
    run_case("an open one of an order", RUNS + RUN_IDS[1], by="python"),
    run_case("of others", RUNS + RUN_IDS[3], expect=404, by="python"),
    run_case("unknown", RUNS + UNKNOWN, expect=404, by="python"),
]


AGEING, STATEMENT = ROOT + "ageing/", ROOT + "statement-of-account/"
OWED = f"{STATEMENT}?contact_id={CONTACT}&currency=eur&direction=payable"

BASE |= {AGEING: AGEING + MINE, STATEMENT: OWED}


def total_of(currency: str, **wanted: Any):  # noqa: ANN201
    return currency_of("totals", currency, **wanted)


CASES += [
    Case(
        "ageing of a project",
        AGEING + MINE + "&as_of=2026-12-31",
        check=total_of("CAD", direction="payable"),
    ),
    Case(
        "ageing with retention held",
        AGEING + MINE + "&as_of=2025-01-01",
        check=total_of("EUR", retention_held="150.00"),
    ),
    Case(
        "ageing after a partial payment",
        AGEING + MINE + "&as_of=2026-02-15&direction=payable",
    ),
    Case(
        "ageing of what is receivable",
        AGEING + MINE + "&direction=receivable",
        check=lambda b: b["totals"] == [],
    ),
    Case("ageing of today", AGEING + MINE),
    Case("ageing of all my projects", AGEING + "?as_of=2026-12-31"),
    Case("ageing of all projects", AGEING + "?as_of=2026-12-31", who="admin"),
    Case("ageing of one entity", AGEING + f"?legal_entity_id={ENTITY}&as_of=2026-12-31"),
    Case(
        "ageing of an empty project",
        AGEING + NOBODY,
        who="admin",
        check=says(groups=[], totals=[]),
    ),
    Case("ageing of others", AGEING + MINE, who="stranger", expect=404),
    Case("ageing on no day", AGEING + "?as_of=2026-02-30", by="python"),
    Case("statement", OWED + "&date_to=2026-12-31", check=says(currency_code="EUR")),
    Case(
        "statement from a day",
        OWED + "&date_from=2026-03-01&date_to=2026-12-31",
        check=says(date_from="2026-03-01"),
    ),
    Case(
        "statement before anything",
        OWED + "&date_to=2020-01-01",
        check=says(lines=[], closing_balance="0.00"),
    ),
    Case(
        "statement of one entity",
        OWED + f"&date_to=2026-12-31&legal_entity_id={ENTITY}",
    ),
    Case(
        "statement in a currency without movements",
        OWED.replace("eur", "JPY"),
        check=says(total_charged="0"),
    ),
    Case("statement for somebody outside", OWED, who="stranger", check=says(lines=[])),
    Case("statement as a sheet", OWED + "&format=csv", by="python"),
    Case(
        "statement without a contact",
        STATEMENT + "?currency=EUR",
        expect=422,
        by="python",
    ),
]


COMMITTED, BILLING = (
    ROOT + "commitments/",
    ROOT + "purchase-orders/{po_id}/line-billing/",
)

BASE |= {COMMITTED: COMMITTED + MINE, BILLING: BILLING.format(po_id=ORDER)}


def first_of(kind: str, **wanted: Any):  # noqa: ANN201
    return lambda body: any(
        item["kind"] == kind and all(item[key] == value for key, value in wanted.items()) for item in body["items"]
    )


CASES += [
    Case(
        "commitments of a project",
        COMMITTED + MINE,
        check=first_of("purchase_order", approved_changes="50.00"),
    ),
    Case(
        "commitments with an agreement",
        COMMITTED + MINE,
        check=first_of("subcontract", approved_changes="25.00"),
    ),
    Case("commitments of a supplier", COMMITTED + MINE + f"&contact_id={CONTACT}"),
    Case(
        "commitments of an empty project",
        COMMITTED + NOBODY,
        who="admin",
        check=says(items=[]),
    ),
    Case("commitments of others", COMMITTED + MINE, who="stranger", expect=404),
    Case("commitments without a project", COMMITTED, expect=422, by="python"),
    Case("billing of an order", BILLING.format(po_id=ORDER), check=says(po_id=ORDER)),
    Case(
        "billing of an order for others",
        BILLING.format(po_id=ORDER),
        who="stranger",
        expect=404,
    ),
    Case(
        "billing of no order",
        BILLING.format(po_id=ID.format(99)),
        expect=404,
        by="python",
    ),
]


DASHBOARD = ROOT + "dashboard/"

BASE |= {DASHBOARD: DASHBOARD + MINE}


async def rated(world: World) -> None:
    """Rates for the project apart: one for USD, none for CAD."""
    await world.db.execute(
        "UPDATE oe_projects_project SET currency = 'EUR', fx_rates = $1::json WHERE id = $2",
        json.dumps([{"code": "usd", "rate": "0.905"}]),
        APART,
    )


CASES += [
    Case("dashboard of a project", DASHBOARD + MINE, check=says(mixed_currencies=True)),
    Case(
        "dashboard with a missing rate",
        DASHBOARD + MINE,
        before=rated,
        check=says(currency="EUR"),
    ),
    Case("dashboard of my projects", DASHBOARD),
    Case("dashboard of all projects", DASHBOARD, who="admin"),
    Case(
        "dashboard of an empty project",
        DASHBOARD + NOBODY,
        who="admin",
        check=says(overdue_count=0),
    ),
    Case("dashboard of others", DASHBOARD + MINE, who="stranger", expect=404),
]


PAYABLES, DRAFTED = (ID.format(876), ID.format(877)), ID.format(884)
DRAFT_LINES = (ID.format(885), ID.format(886))
RUN, ITEM, LOG_ROW = (
    "oe_finance_payment_run",
    "oe_finance_payment_run_item",
    "INSERT oe_activity_log",
)


CHECK = ROOT + "invoices/posting-check/"


def weighed(name: str, sent: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    """An invoice as it is typed, weighed against the order (WEIGHED) or what `sent` names."""
    body = {"project_id": "{shared}", "contact_id": CONTACT, "currency_code": "EUR", **sent}
    how.setdefault("leaves", {})
    return Case(f"posting check: {name}", CHECK, method="POST", body=body, expect=expect, **how)


def broken(rule: str, **wanted: Any):  # noqa: ANN201
    return lambda body: (
        any(row["rule_id"] == f"invoice_posting.{rule}" and not row["passed"] for row in body["report"]["results"])
        and all(body[key] == value for key, value in wanted.items())
    )


CASES += [
    weighed("no commitment", {"amount_subtotal": "10"}, check=says(blocking=False, commitment=None)),
    weighed(
        "within the order",
        {"purchase_order_id": ORDER, "amount_subtotal": "10", "retention_amount": "0.50"},
        check=says(blocking=False),
    ),
    weighed(
        "over the order and its line",
        {
            "purchase_order_id": ORDER,
            "amount_subtotal": "5000.01",
            "lines": [{"po_line_id": ORDER_LINES[0], "amount": "5000"}, {"amount": "0.01"}],
        },
        check=broken("po_line_within_balance", override_allowed=True),
    ),
    weighed(
        "another currency than the order's",
        {"purchase_order_id": ORDER, "currency_code": "usd", "amount_subtotal": "10"},
        check=broken("commitment_currency", override_allowed=False),
    ),
    weighed(
        "no retention held",
        {"purchase_order_id": ORDER, "amount_subtotal": "100.10"},
        check=broken("commitment_retention"),
    ),
    weighed("over the agreement", {"subcontract_agreement_id": AGREEMENT, "amount_subtotal": "9999"}),
    weighed(
        "a number entered before",
        {"invoice_number": "w53 15", "amount_subtotal": "1"},
        check=broken("duplicate_number"),
    ),
    weighed(
        "the same total and day",
        {"invoice_number": "N-1", "invoice_date": "2026-01-05", "amount_subtotal": "0", "amount_total": "0"},
    ),
    weighed(
        "a payment planned before the invoice",
        {"invoice_date": "2026-03-02", "scheduled_payment_date": "2026-03-01", "amount_subtotal": "1"},
        check=broken("payment_date_before_invoice"),
    ),
    weighed("a saved invoice with its own lines", {"invoice_id": BOOKS[15], "invoice_number": "W53-15"}),
    weighed("a receivable", {"invoice_direction": "receivable", "amount_subtotal": "5"}),
    weighed("in German", {"purchase_order_id": ORDER, "amount_subtotal": "5000"}, headers={"Accept-Language": "de"}),
    weighed("an unknown order", {"purchase_order_id": UNKNOWN}, 404, by="python"),
    weighed("an unknown invoice", {"invoice_id": UNKNOWN}, 404, by="python"),
    weighed("a negative amount", {"amount_subtotal": "-1"}, 422, by="python"),
    weighed("a viewer", {"amount_subtotal": "1"}, who="viewer"),
    weighed("somebody outside", {"amount_subtotal": "1"}, 404, who="stranger"),
]


async def undrafted(world: World) -> None:
    for table, ids in (
        (ITEM, DRAFT_LINES),
        (RUN, (DRAFTED,)),
        ("oe_finance_payment", PAYABLES),
        ("oe_finance_invoice", PAYABLES),
    ):
        await world.db.execute(f"DELETE FROM {table} WHERE id = ANY($1)", list(ids))


async def drafted(world: World) -> None:
    """Two CHF supplier invoices that name no order, one partly paid, and a draft run of them."""
    await undrafted(world)
    for at, (invoice, status, total) in enumerate(
        zip(PAYABLES, ("approved", "pending"), ("1000.00", "250.55"), strict=True)
    ):
        await world.fill(
            "oe_finance_invoice",
            id=invoice,
            project_id=APART,
            contact_id=CONTACT,
            currency_code="CHF",
            amount_total=Decimal(total),
            retention_amount=Decimal("50.00") if at == 0 else Decimal("0"),
            invoice_direction="payable",
            invoice_number=f"CHF-{at}",
            invoice_date="2026-01-05",
            due_date=f"2026-0{2 + at}-01",
            status=status,
            metadata="{}",
        )
    await world.fill(
        "oe_finance_payment",
        id=PAYABLES[0],
        invoice_id=PAYABLES[0],
        payment_date="2026-02-01",
        amount=Decimal("300.00"),
        currency_code="CHF",
        is_refund=False,
        idempotency_key="H-0",
    )
    await world.fill(
        RUN,
        id=DRAFTED,
        run_number="PAY-CHF",
        currency_code="CHF",
        payment_date="2026-05-01",
        due_by="2026-05-31",
        status="draft",
        created_by=world.people["ann"],
        metadata="{}",
    )
    for line, invoice in zip(DRAFT_LINES, PAYABLES, strict=True):
        await world.fill(
            ITEM,
            id=line,
            run_id=DRAFTED,
            invoice_id=invoice,
            project_id=APART,
            contact_id=CONTACT,
            amount=Decimal("100.00"),
            open_at_proposal=Decimal("100.00"),
        )


def run_change(
    name: str,
    path: str,
    leaves: dict[str, int],
    body: Any = None,
    method: str = "POST",
    **how: Any,
) -> Case:
    how.setdefault("who", "manager")
    how.setdefault("before", drafted)
    return Case(f"payment runs: {name}", path, method=method, body=body, leaves=leaves, **how)


async def free(world: World) -> None:
    """The same invoices with no run of their own."""
    await drafted(world)
    await world.db.execute(f"DELETE FROM {ITEM} WHERE run_id = $1", DRAFTED)
    await world.db.execute(f"DELETE FROM {RUN} WHERE id = $1", DRAFTED)


async def by_manager(world: World) -> None:
    await drafted(world)
    await world.db.execute(f"UPDATE {RUN} SET created_by = $1 WHERE id = $2", world.people["manager"], DRAFTED)


ONE_RUN = RUNS + DRAFTED
LINE = f"{ONE_RUN}/items/{DRAFT_LINES[0]}"
NEW = {"currency_code": "chf", "payment_date": "2026-05-01", "legal_entity_id": ENTITY}
TOUCHED = {f"UPDATE {RUN}": 1, LOG_ROW: 1}
ITEM_CHANGED = {f"UPDATE {ITEM}": 1, LOG_ROW: 1}

CASES += [
    run_change("an open one", ONE_RUN, {}, method="GET", check=says(total="200.00", issues=[])),
    run_change(
        "drawn up with everything already taken",
        RUNS,
        {},
        NEW,
        expect=422,
        by="python",
    ),
    run_change(
        "drawn up",
        RUNS,
        {f"INSERT {RUN}": 1, f"INSERT {ITEM}": 2, LOG_ROW: 1},
        NEW,
        before=free,
        expect=201,
        check=says(total="900.55", item_count=2),
    ),
    run_change(
        "nothing falls due",
        RUNS,
        {},
        NEW | {"currency_code": "SEK"},
        expect=422,
        by="python",
    ),
    run_change(
        "no such day",
        RUNS,
        {},
        NEW | {"payment_date": "2026-02-30"},
        expect=422,
        by="python",
    ),
    run_change(
        "an amount changed",
        LINE,
        ITEM_CHANGED,
        {"amount": "12.345"},
        method="PATCH",
        check=says(total="112.34"),
    ),
    run_change(
        "an amount over what is open",
        LINE,
        {},
        {"amount": "9999"},
        method="PATCH",
        expect=422,
        by="python",
    ),
    run_change(
        "an amount of nothing",
        LINE,
        {},
        {"amount": "0"},
        method="PATCH",
        expect=422,
        by="python",
    ),
    run_change(
        "a line removed",
        LINE,
        {f"DELETE {ITEM}": 1, LOG_ROW: 1},
        method="DELETE",
        check=says(item_count=1),
    ),
    run_change(
        "approved",
        ONE_RUN + "/approve/",
        TOUCHED,
        check=says(status="approved", issues=[]),
    ),
    run_change(
        "approved by its author",
        ONE_RUN + "/approve/",
        TOUCHED,
        before=by_manager,
        check=lambda b: [i["code"] for i in b["issues"]] == ["same_person"],
    ),
    run_change("cancelled", ONE_RUN + "/cancel/", TOUCHED, check=says(status="cancelled")),
    run_change(
        "cancelled from outside",
        ONE_RUN + "/cancel/",
        {},
        who="stranger",
        expect=404,
        by="python",
    ),
]


async def no_budget(world: World) -> None:
    await world.db.execute("DELETE FROM oe_finance_budget WHERE project_id = $1", APART)


def new_line(name: str, sent: dict[str, Any], rows: int = 1, **how: Any) -> Case:
    how.setdefault("before", no_budget)
    how.setdefault("expect", 201)
    how.setdefault("leaves", {"INSERT oe_finance_budget": rows} if rows else {})
    body = {"project_id": "{shared}", **sent}
    return Case(f"budget line: {name}", BUDGETS, method="POST", body=body, **how)


# A line without a revised figure gets the original one in a second step.
REVISED = {"INSERT oe_finance_budget": 1, "UPDATE oe_finance_budget": 1}

CASES += [
    new_line(
        "the revised figure follows the original",
        {"original_budget": "1000.50", "category": "labor"},
        leaves=REVISED,
    ),
    new_line(
        "in another currency",
        {"currency_code": "USD", "original_budget": "10", "revised_budget": "20.05"},
    ),
    new_line(
        "in a currency with no records",
        {"currency_code": "XAU", "wbs_id": "01", "actual": "3.25"},
    ),
    new_line("nothing but the project", {}, leaves=REVISED),
    new_line("three places", {"original_budget": "1.005"}, by="python", leaves=REVISED),
    new_line("negative", {"committed": "-1"}, 0, expect=422, by="python"),
    new_line("with metadata", {"metadata": {"note": "x"}}, by="python", leaves=REVISED),
    new_line("somebody outside", {}, 0, who="stranger", expect=404),
]


def pay(name: str, sent: dict[str, Any], rows: int = 1, **how: Any) -> Case:
    how.setdefault("before", no_budget)
    how.setdefault("expect", 201)
    how.setdefault("who", "manager")
    leaves = {"INSERT oe_finance_payment": rows, LOG_ROW: rows} if rows else {}
    body = {
        "invoice_id": BOOKS[15],
        "payment_date": "2026-03-05",
        "amount": "10.50",
        **sent,
    }
    return Case(
        f"payment: {name}",
        ROOT + "payments/",
        method="POST",
        body=body,
        leaves=leaves,
        **how,
    )


CASES += [
    pay("in the invoice currency", {"currency_code": "EUR", "reference": " R-1 "}),
    pay("no currency", {}),
    pay(
        "another currency with a rate",
        {"currency_code": "USD", "exchange_rate_snapshot": "0.905000"},
    ),
    pay(
        "another currency without one",
        {"currency_code": "USD"},
        0,
        expect=400,
        by="python",
    ),
    pay("a key sent twice", {"idempotency_key": "K-1"}, again=201),
    pay(
        "a refund within what was paid",
        {"is_refund": True, "amount": "0.05", "currency_code": "EUR"},
    ),
    pay(
        "a refund over it",
        {"is_refund": True, "amount": "999999", "currency_code": "EUR"},
        0,
        expect=400,
        by="python",
    ),
    pay("three places", {"amount": "1.005"}, by="python"),
    pay("nothing", {"amount": "0"}, 0, expect=422, by="python"),
    pay("held back", {"withholding_amount": "1"}, 0, expect=422, by="python"),
    pay("by an editor", {}, 0, who="ann", expect=403, by="python"),
    pay("somebody outside", {}, 0, who="stranger", expect=404),
    pay("an unknown invoice", {"invoice_id": UNKNOWN}, 0, expect=404, by="python"),
]


NEW_INVOICE, ITEM_ROW = "INSERT oe_finance_invoice", "INSERT oe_finance_invoice_item"
TWO_LINES = [
    {
        "description": "Cement",
        "quantity": "2",
        "unit": "t",
        "unit_rate": "50",
        "amount": "100",
        "vat_rate": "19",
    },
    {
        "description": " Sand ",
        "amount": "0.01",
        "vat_rate": "7.00",
        "sort_order": 5,
        "wbs_id": "01",
    },
]


def raised(name: str, sent: dict[str, Any], lines: int = 0, many: int = 1, **how: Any) -> Case:
    how.setdefault("before", no_budget)
    how.setdefault("expect", 201)
    body = {
        "project_id": "{shared}",
        "invoice_direction": "payable",
        "currency_code": "EUR",
        **sent,
    }
    leaves = {NEW_INVOICE: many} if many else {}
    if many and lines:
        leaves[ITEM_ROW] = lines * many
    return Case(f"new invoice: {name}", ROOT, method="POST", body=body, leaves=leaves, **how)


def refused(name: str, sent: dict[str, Any], expect: int, **how: Any) -> Case:
    return raised(name, sent, many=0, expect=expect, by="python", **how)


CASES += [
    raised(
        "a number is given out",
        {"amount_subtotal": "100.01", "tax_amount": "19", "line_items": TWO_LINES},
        2,
    ),
    raised(
        "receivable, its total stated",
        {"invoice_direction": "receivable", "amount_total": "0.02"},
    ),
    raised(
        "submitted",
        {"status": "pending", "contact_id": CONTACT, "due_date": "2026-05-01"},
    ),
    raised(
        "a number of its own",
        {"invoice_number": "A/7", "metadata": {"note": "x", "commitment_override": 1}},
    ),
    raised("metadata in the order sent", {"metadata": {"zeta": 1, "a": {"yy": 2, "b": 3}}}),
    raised("sent twice under one number", {"invoice_number": "A/8"}, again=409),
    raised("sent twice without one", {}, many=2, again=201),
    raised(
        "the number is taken",
        {"invoice_number": "CHF-0"},
        before=drafted,
        many=0,
        expect=409,
        by="python",
    ),
    refused("the total is off", {"amount_subtotal": "10", "amount_total": "10.03"}, 400),
    refused("the lines are off", {"amount_subtotal": "9", "line_items": TWO_LINES}, 400),
    refused("no such status", {"status": "lost"}, 400),
    refused("no such direction", {"invoice_direction": "sideways"}, 422),
    refused("a null tax", {"tax_amount": None}, 422),
    refused("a negative amount", {"amount_subtotal": "-1"}, 422),
    refused("an unknown order", {"purchase_order_id": UNKNOWN}, 422),
    raised("somebody outside", {}, many=0, expect=404, who="stranger"),
    raised("an unknown project", {"project_id": UNKNOWN}, many=0, expect=404),
    refused("by a viewer", {}, 403, who="viewer"),
    raised("approved at once", {"status": "approved"}, by="python"),
]


async def open_books(world: World) -> None:
    await drafted(world)
    await no_budget(world)


def amended(name: str, at: int, body: Any, rows: int = 1, **how: Any) -> Case:
    """A change of the approved (0) or the pending (1) CHF invoice."""
    how.setdefault("before", open_books)
    leaves = {"UPDATE oe_finance_invoice": rows} if rows else {}
    path = ROOT + PAYABLES[at]
    return Case(f"invoice change: {name}", path, method="PATCH", body=body, leaves=leaves, **how)


def kept(name: str, at: int, body: Any, expect: int, **how: Any) -> Case:
    return amended(name, at, body, rows=0, expect=expect, by="python", **how)


CASES += [
    amended(
        "figures of a pending one",
        1,
        {"amount_subtotal": "200", "tax_amount": "38.5"},
        rows=2,
        again=200,
    ),
    amended(
        "its total stated",
        1,
        {"amount_subtotal": "200", "tax_amount": "38", "amount_total": "238.01"},
    ),
    amended(
        "back to draft",
        1,
        {"status": "draft", "notes": " held ", "due_date": "2026-06-01"},
        rows=2,
        again=200,
    ),
    amended("cancelled after approval", 0, {"status": "cancelled"}, rows=2, again=200),
    amended(
        "a note on an approved one",
        0,
        {"notes": None, "scheduled_payment_date": "2099-01-15"},
    ),
    kept("an approved amount", 0, {"amount_subtotal": "1"}, 409),
    kept("the total is off", 1, {"amount_total": "1"}, 400),
    kept("no such status", 1, {"status": "lost"}, 400),
    kept("no such move", 0, {"status": "draft"}, 400),
    kept("a negative amount", 1, {"tax_amount": "-1"}, 422),
    kept("by a viewer", 1, {"notes": "x"}, 403, who="viewer"),
    amended("somebody outside", 1, {"notes": "x"}, rows=0, expect=404, who="stranger"),
    Case(
        "invoice change: new lines",
        ROOT + PAYABLES[1],
        method="PATCH",
        body={"line_items": []},
        by="python",
        before=open_books,
        leaves=None,
    ),
]


SPINE_ITEMS = (ID.format(887), ID.format(888), ID.format(889))


async def unspined(world: World) -> None:
    """The open books, with a net figure to post and no cost posted yet."""
    await world.db.execute("DELETE FROM oe_finance_invoice_item WHERE id = ANY($1)", list(SPINE_ITEMS))
    await open_books(world)
    await world.db.execute("DELETE FROM oe_costmodel_budget_line WHERE project_id = $1", APART)
    await world.db.execute("UPDATE oe_projects_project SET currency = 'CHF' WHERE id = $1", APART)
    await world.db.execute("UPDATE oe_finance_invoice SET amount_subtotal = 900 WHERE id = $1", PAYABLES[0])


def held(name: str, at: int, sent: dict[str, Any], rows: int = 1, **how: Any) -> Case:
    """A payment with retainage against the approved (0) or the pending (1) CHF invoice."""
    how.setdefault("before", open_books)
    how.setdefault("expect", 201)
    how.setdefault("who", "manager")
    leaves = {"INSERT oe_finance_payment": rows, LOG_ROW: rows} if rows else {}
    path = f"{ROOT}invoices/{PAYABLES[at]}/record-payment/"
    body = {"payment_date": "2026-03-05", **sent}
    return Case(f"held back: {name}", path, method="POST", body=body, leaves=leaves, **how)


async def withdrawn(world: World) -> None:
    await open_books(world)
    await world.db.execute("UPDATE oe_finance_invoice SET status = 'cancelled' WHERE id = $1", PAYABLES[0])


def not_held(name: str, sent: dict[str, Any], expect: int, **how: Any) -> Case:
    return held(name, 0, sent, rows=0, expect=expect, by="python", **how)


CASES += [
    held("the share of the retainage", 0, {"amount": "95", "currency_code": "CHF"}),
    held("a share that rounds", 0, {"amount": "100.01", "reference": " R-2 "}),
    held("the retainage stated", 0, {"amount": "10", "withholding_amount": "0.0050"}),
    held("all that is open, not yet approved", 1, {}),
    held("a rate with a leading zero", 0, {"amount": "1", "exchange_rate_snapshot": "01.5"}),
    held("a key sent twice", 1, {"amount": "1", "idempotency_key": "H-1"}, again=201),
    Case(
        "held back: what settles it, then again",
        f"{ROOT}invoices/{PAYABLES[0]}/record-payment/",
        method="POST",
        body={"payment_date": "2026-03-05"},
        before=unspined,
        who="manager",
        expect=201,
        again=409,
    ),
    held("a day there is not", 0, {"payment_date": "2026-02-31", "amount": "1"}),
    held("the key of an earlier payment", 0, {"amount": "7", "idempotency_key": "H-0"}, rows=0),
    held("the key of another invoice", 1, {"amount": "1", "idempotency_key": "H-0"}, rows=0, expect=409),
    held("a cancelled invoice", 0, {"amount": "1"}, rows=0, expect=409, before=withdrawn),
    held("another currency", 0, {"amount": "1", "currency_code": "EUR"}, rows=0, expect=422),
    not_held("nothing", {"amount": "0"}, 409),
    not_held("a negative amount", {"amount": "-1"}, 422),
    not_held("by an editor", {"amount": "1"}, 403, who="ann"),
    held("somebody outside", 0, {"amount": "1"}, rows=0, expect=404, who="stranger"),
    Case(
        "held back: an unknown invoice",
        f"{ROOT}invoices/{UNKNOWN}/record-payment/",
        method="POST",
        body={"payment_date": "2026-03-05"},
        who="manager",
        expect=404,
        by="python",
        leaves={},
    ),
    Case(
        "invoice change: an unknown one",
        ROOT + UNKNOWN,
        method="PATCH",
        body={"notes": "x"},
        expect=404,
        by="python",
        leaves={},
    ),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "account: every field", "metadata"),
]

# The record of the first case is in a project these two are in the team of.
READERS = dict.fromkeys(
    (
        "POST /api/v1/finance/invoices/{invoice_id}/record-payment/",
        "PATCH /api/v1/finance/payment-runs/{run_id}/items/{item_id}",
        "DELETE /api/v1/finance/payment-runs/{run_id}/items/{item_id}",
        "POST /api/v1/finance/payment-runs/{run_id}/approve/",
        "POST /api/v1/finance/payment-runs/{run_id}/cancel/",
    ),
    Reader(("manager", "superuser"), refused=404),
) | {
    # Its project has no accounts yet, and only the lead may open it.
    f"POST {SEEDED}": Reader(("lead",), refused=404, by="rust"),
}
# Python stores the accounts first and their parents after that.
IN_STEPS = {f"POST {SEEDED}"}


async def agreed(world: World) -> None:
    await unspined(world)
    await world.db.execute(f"UPDATE {RUN} SET status = 'approved' WHERE id = $1", DRAFTED)


async def settling(world: World) -> None:
    """The run pays all that is open on the approved invoice and nothing is held back on it."""
    await agreed(world)
    await world.db.execute("UPDATE oe_finance_invoice SET retention_amount = 0 WHERE id = $1", PAYABLES[0])
    await world.db.execute(f"UPDATE {ITEM} SET amount = 700 WHERE id = $1", DRAFT_LINES[0])


async def converted(world: World) -> None:
    await settling(world)
    await world.db.execute(
        "UPDATE oe_projects_project SET currency = 'EUR', fx_rates = $1::json WHERE id = $2",
        json.dumps([{"code": "chf", "rate": "1.0525"}]),
        APART,
    )


async def itemised(world: World) -> None:
    """Lines under an alias of a cost type, under a legacy category and under no known one."""
    await settling(world)
    for at, (item, kind, amount) in enumerate(
        zip(SPINE_ITEMS, ("Machinery", "overhead", "nonsense"), ("600.00", "200.00", "100.00"), strict=True)
    ):
        await world.fill(
            "oe_finance_invoice_item",
            id=item,
            invoice_id=PAYABLES[0],
            description=f"line {at}",
            quantity=Decimal("1"),
            unit_rate=Decimal(amount),
            amount=Decimal(amount),
            cost_category=kind,
            sort_order=at,
        )


async def overpaid(world: World) -> None:
    await agreed(world)
    await world.db.execute(f"UPDATE {ITEM} SET amount = 9999 WHERE id = $1", DRAFT_LINES[0])


EXECUTE = ONE_RUN + "/execute/"
RAN = {"INSERT oe_finance_payment": 2, f"UPDATE {RUN}": 1, f"UPDATE {ITEM}": 2, LOG_ROW: 3}


def executed(name: str, before: Any, **how: Any) -> Case:
    how.setdefault("check", says(status="executed"))
    return run_change(f"executed: {name}", EXECUTE, how.pop("leaves", None), before=before, **how)


def unexecuted(name: str, expect: int, before: Any = agreed, path: str = EXECUTE, **how: Any) -> Case:
    return run_change(f"not executed: {name}", path, {}, before=before, expect=expect, by="python", **how)


CASES += [
    executed("part payments", agreed, leaves=RAN),
    executed("then once more", agreed, again=409),
    executed("an invoice settled, its cost posted", settling, again=409),
    executed("four at once", settling, together=4, statuses=(200, 409)),
    executed("posted in the project currency", converted),
    executed("posted by cost type", itemised),
    unexecuted("still a draft", 409, unspined),
    unexecuted("more than is open", 422, overpaid),
    unexecuted("unknown", 404, path=RUNS + UNKNOWN + "/execute/"),
    unexecuted("by an editor", 403, who="ann"),
    unexecuted("somebody outside", 404, who="stranger"),
]


# The invoice inbox: the list, one document with its checks and proposal, entry by hand and the steps
# before approval.

INBOX = ROOT + "inbox"
TYPED, CODED, RETURNED, REFUSED_ONE, SEALED, THEIRS = (ID.format(at) for at in range(700, 706))
CHART_ROWS = [ID.format(at) for at in range(706, 709)]
PRICED_LINE = ID.format(709)
CAPTURES = "oe_finance_captured_invoice"
TAKEN = {f"UPDATE {CAPTURES}": 1, "INSERT oe_activity_log": 1}
ENTERED = {f"INSERT {CAPTURES}": 1, f"UPDATE {CAPTURES}": 1, "INSERT oe_activity_log": 1}


def capture(row: str, step: str = "") -> str:
    return f"{INBOX}/{row}" + (f"/{step}" if step else "")


async def uninboxed(world: World) -> None:
    mine = [TYPED, CODED, RETURNED, REFUSED_ONE, SEALED, THEIRS]
    await world.db.execute(
        f"DELETE FROM {CAPTURES} WHERE id = ANY($1) OR supplier_name = 'Inbox Hand GmbH'",
        mine,
    )
    await world.db.execute("DELETE FROM oe_activity_log WHERE entity_id = ANY($1)", mine)
    await world.db.execute("DELETE FROM oe_finance_ledger_account WHERE id = ANY($1)", CHART_ROWS)
    await world.db.execute("DELETE FROM oe_costmodel_cost_line WHERE id = $1", PRICED_LINE)


async def inboxed(world: World) -> None:
    """One document in each state, a small chart and one cost line."""
    await uninboxed(world)
    for row, (code, name, kind) in zip(
        CHART_ROWS,
        (
            ("2000-IN", "Accounts Payable Inbox", "liability"),
            ("5020-IN", "Direct Materials Inbox", "expense"),
            ("2300-IN", "Input VAT Inbox", "asset"),
        ),
        strict=True,
    ):
        await world.fill(
            "oe_finance_ledger_account",
            id=row,
            project_id=APART,
            account_code=code,
            name=name,
            account_type=kind,
            normal_balance="credit" if kind == "liability" else "debit",
            is_active=True,
            metadata="{}",
        )
    await world.fill(
        "oe_costmodel_cost_line",
        id=PRICED_LINE,
        project_id=APART,
        code="IN-01",
        metadata="{}",
    )
    await documents(world)


async def documents(world: World) -> None:
    """The documents alone: the general cases run without the chart."""
    lines = [
        {
            "description": "Concrete supply",
            "quantity": "1",
            "unit_rate": "110",
            "amount": "110",
            "cost_code": "IN-01",
        },
        {"description": "Discount", "amount": "-10.00"},
    ]
    for at, (row, project, status, values) in enumerate(
        (
            (
                TYPED,
                APART,
                "captured",
                {"line_items": json.dumps(lines), "invoice_number": "IN-1"},
            ),
            (
                CODED,
                APART,
                "coded",
                {"invoice_number": "IN-2", "amount_gross": Decimal("130.00")},
            ),
            (
                RETURNED,
                APART,
                "queried",
                {"invoice_number": "", "supplier_name": "", "currency_code": ""},
            ),
            (
                REFUSED_ONE,
                APART,
                "rejected",
                {"invoice_number": "IN-4", "po_reference": "PO-NONE"},
            ),
            (SEALED, APART, "posted", {"invoice_number": "IN-5"}),
            (THEIRS, world.projects["foreign"], "captured", {"invoice_number": "IN-6"}),
        )
    ):
        typed = {
            "supplier_name": "Inbox Beton AG",
            "currency_code": "EUR",
            "amount_net": Decimal("100.00"),
            "amount_tax": Decimal("19.00"),
            "amount_gross": Decimal("119.00"),
            "metadata": json.dumps({"currency": {"source": "project"}}),
        } | values
        await world.fill(
            CAPTURES,
            id=row,
            project_id=project,
            status=status,
            doc_kind="invoice",
            direction="payable",
            extraction_engine="manual",
            created_at=START + timedelta(minutes=at),
            updated_at=START + timedelta(minutes=at),
            **typed,
        )


def boxed(name: str, path: str, body: Any = None, leaves: dict | None = None, **how: Any) -> Case:
    how.setdefault("before", inboxed)
    method = how.pop("method", "POST")
    return Case(
        name,
        path,
        method=method,
        body=body,
        leaves=TAKEN if leaves is None else leaves,
        **how,
    )


def seen(name: str, path: str, **how: Any) -> Case:
    how.setdefault("before", inboxed)
    return Case(name, path, **how)


def codes(*wanted: str) -> Any:
    return lambda b: [finding["code"] for finding in b["validation"]] == list(wanted)


OF_APART = f"{INBOX}?project_id={APART}"
HAND = {
    "project_id": APART,
    "supplier_name": " Inbox Hand GmbH ",
    "invoice_number": "IN-9",
    "invoice_date": "2026-03-01",
    "currency_code": "eur",
    "amount_net": "100",
    "amount_tax": "19.0",
    "amount_gross": "119.005",
    "category": "material",
    "line_items": [{"description": "Steel", "amount": "100"}],
}
BOOKING = {
    "expense_account": "5020-IN",
    "payable_account": "2000-IN",
    "tax_account": "2300-IN",
}

BASE |= {
    f"GET {INBOX}": OF_APART,
    INBOX + "/{capture_id}": capture(TYPED),
    f"POST {INBOX}/manual": INBOX + "/manual",
    f"PATCH {INBOX}/{{capture_id}}": capture(TYPED),
    f"POST {INBOX}/{{capture_id}}/code": capture(TYPED, "code"),
    f"POST {INBOX}/{{capture_id}}/reject": capture(TYPED, "reject"),
    f"POST {INBOX}/{{capture_id}}/query": capture(TYPED, "query"),
    f"POST {INBOX}/{{capture_id}}/reopen": capture(REFUSED_ONE, "reopen"),
}
BODY |= {
    f"POST {INBOX}/manual": HAND | {"project_id": "{project_id}"},
    f"PATCH {INBOX}/{{capture_id}}": {"supplier_name": "Inbox Stahl AG"},
    f"POST {INBOX}/{{capture_id}}/reject": {"reason": "not ours"},
    f"POST {INBOX}/{{capture_id}}/query": {"note": "which site?"},
}

CASES += [
    seen("inbox of a project", OF_APART, check=lambda b: b["total"] >= 5),
    seen("inbox, one state, a page", OF_APART + "&status=queried&limit=1&offset=0"),
    seen("inbox of a project of others", OF_APART, who="stranger", expect=404),
    seen("inbox without a project", INBOX, expect=422, by="python"),
    seen("inbox, a page of none", OF_APART + "&limit=0", expect=422, by="python"),
    seen(
        "a captured document",
        capture(TYPED),
        check=lambda b: b["booking_proposal"]["expense_account"] and b["currency_assumed"],
    ),
    seen(
        "a coded document that does not add up",
        capture(CODED),
        check=lambda b: "amount_mismatch" in [finding["code"] for finding in b["validation"]],
    ),
    seen("a returned document with little in it", capture(RETURNED)),
    seen("a refused document with an order nobody has", capture(REFUSED_ONE)),
    seen(
        "a posted document",
        capture(SEALED),
        check=lambda b: b["booking_proposal"] is None,
    ),
    seen("a document of others", capture(THEIRS), who="stranger", expect=404),
    seen("a document, unknown", capture(UNKNOWN), expect=404, by="python"),
    boxed("a document typed in", INBOX + "/manual", HAND, ENTERED, expect=201),
    boxed(
        "a delivery note typed in with almost nothing",
        INBOX + "/manual",
        {
            "project_id": APART,
            "doc_kind": "delivery_note",
            "supplier_name": "Inbox Hand GmbH",
            "currency_code": "CHF",
        },
        ENTERED,
        expect=201,
    ),
    boxed(
        "typed in by somebody outside",
        INBOX + "/manual",
        HAND,
        {},
        who="stranger",
        expect=404,
    ),
    boxed(
        "typed in with a negative sum",
        INBOX + "/manual",
        HAND | {"amount_net": "-1"},
        {},
        expect=422,
        by="python",
    ),
    boxed(
        "a document edited",
        capture(TYPED),
        {
            "supplier_name": "Inbox Stahl AG",
            "amount_gross": "119.5",
            "currency_confirmed": True,
            "category": "equipment",
            "line_items": [{"description": "Steel", "amount": "100.00", "cost_code": "NOPE"}],
        },
        method="PATCH",
    ),
    boxed(
        "edited to another currency",
        capture(CODED),
        {"currency_code": "chf"},
        method="PATCH",
    ),
    boxed(
        "edited with what it already says",
        capture(TYPED),
        {"supplier_name": "Inbox Beton AG", "amount_net": "100"},
        {"INSERT oe_activity_log": 1},
        method="PATCH",
    ),
    boxed(
        "a posted document edited",
        capture(SEALED),
        {"supplier_name": "x"},
        {},
        method="PATCH",
        expect=409,
        by="python",
    ),
    boxed(
        "a document of others edited",
        capture(THEIRS),
        {"supplier_name": "x"},
        {},
        method="PATCH",
        who="stranger",
        expect=404,
    ),
    boxed("a document booked", capture(TYPED, "code"), BOOKING | {"cost_code": "IN-01"}),
    boxed(
        "booked without an account",
        capture(TYPED, "code"),
        {"payable_account": "2000-IN"},
        {},
        expect=422,
        by="python",
    ),
    boxed(
        "booked without a number",
        capture(RETURNED, "code"),
        BOOKING,
        {},
        expect=422,
        by="python",
    ),
    boxed(
        "a refused document booked",
        capture(REFUSED_ONE, "code"),
        BOOKING,
        {},
        expect=409,
    ),
    boxed(
        "a document of others booked",
        capture(THEIRS, "code"),
        BOOKING,
        {},
        who="stranger",
        expect=404,
    ),
    boxed(
        "a document refused",
        capture(CODED, "reject"),
        {"reason": " not ours "},
        who="admin",
    ),
    boxed(
        "a posted document refused",
        capture(SEALED, "reject"),
        {"reason": "late"},
        {},
        who="admin",
        expect=409,
    ),
    boxed(
        "refused without a reason",
        capture(CODED, "reject"),
        {"reason": "  "},
        {},
        who="admin",
        expect=422,
        by="python",
    ),
    boxed(
        "a document of others refused",
        capture(THEIRS, "reject"),
        {"reason": "x"},
        {},
        who="stranger",
        expect=404,
    ),
    boxed("a document queried", capture(TYPED, "query"), {"note": "which site?"}),
    boxed("queried twice", capture(RETURNED, "query"), {"note": "again"}, {}, expect=409),
    boxed(
        "a document of others queried",
        capture(THEIRS, "query"),
        {"note": "x"},
        {},
        who="stranger",
        expect=404,
    ),
    boxed("a document reopened", capture(REFUSED_ONE, "reopen")),
    boxed("an open document reopened", capture(TYPED, "reopen"), leaves={}, expect=409),
    boxed(
        "a document of others reopened",
        capture(THEIRS, "reopen"),
        leaves={},
        who="stranger",
        expect=404,
    ),
]

BASE |= {
    INBOX + "/{capture_id}/verify": capture(TYPED, "verify"),
    f"POST {INBOX}/{{capture_id}}/propose-booking": capture(TYPED, "propose-booking"),
}
CASES += [
    seen("the seal of an open document", capture(TYPED, "verify"), check=lambda b: b["sealed"] is False),
    seen("the seal of a document of others", capture(THEIRS, "verify"), who="stranger", expect=404),
    boxed("a booking suggested", capture(TYPED, "propose-booking"), leaves={}, check=lambda b: b["confidence"] > 0),
    boxed("a booking suggested for little", capture(RETURNED, "propose-booking"), leaves={}),
    boxed("a suggestion for others", capture(THEIRS, "propose-booking"), leaves={}, who="stranger", expect=404),
]

CASES += [
    boxed(f"{step} of a document of others", capture(THEIRS, step), body, {}, who="stranger", expect=404)
    for step, body in (("code", BOOKING), ("reject", {"reason": "no"}), ("query", {"note": "no"}), ("reopen", None))
] + [
    boxed(
        "edit of a document of others",
        capture(THEIRS),
        {"supplier_name": "X"},
        {},
        method="PATCH",
        who="stranger",
        expect=404,
    )
]
