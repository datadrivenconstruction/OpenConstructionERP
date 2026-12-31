"""Earned value, the chart of accounts, connectors, the invoice inbox and the Turkish e-invoice fields."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

ID = "8a6f0000-0000-4000-8000-{:012}"
APART = ID.format(950)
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


async def more(world: World) -> None:
    """Budget lines, a contact, invoice lines, a captured invoice with its trail and two export batches."""
    foreign = world.projects["foreign"]
    await world.fill("oe_projects_wbs", id=WBS, project_id=APART, code="01", name="Rohbau", metadata="{}")
    for at, (project, category, amounts) in enumerate(
        (
            (APART, "material", ("1000.00", "1000.00", "200.00", "100.00", "0.00")),
            (APART, "labor", ("300.00", "300.00", "0.00", "250.00", "0.00")),
            (APART, "plant", ("0.00", "0.00", "0.00", "0.00", "50.00")),
            (foreign, "material", ("1.00", "1.00", "0.00", "0.00", "0.00")),
        )
    ):
        names = ("original_budget", "revised_budget", "committed", "actual", "forecast_final")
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
            "oe_finance_booking_batch_item", id=ID.format(944 + at), batch_id=BATCHES_IDS[at], invoice_id=row_id
        )


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    foreign = world.projects["foreign"]
    for at, (project, day, values) in enumerate(
        (
            (APART, "2026-02-01", {"bac": "1000.00", "pv": "400", "spi": "0.95", "metadata": json.dumps({"a": [1.5]})}),
            (APART, "2026-03-01", {"ev": "12.3450"}),
            (APART, "2026-03-01", {"ac": "-7"}),
            (foreign, "2026-04-01", {}),
        )
    ):
        row = {"project_id": project, "snapshot_date": day, "metadata": "{}", **values}
        await world.fill(
            "oe_finance_evm_snapshot", id=ID.format(980 + at), created_at=START + timedelta(minutes=at), **row
        )
    for at, (project, code, values) in enumerate(
        (
            (APART, "1000", {"is_cash": True, "statement_section": "current_assets"}),
            (None, "0999", {"currency_code": "EUR"}),
            (APART, "2000", {"is_active": False, "account_type": "liability", "parent_id": ID.format(985)}),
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
        (CONNECTOR, APART, {"credentials": "secret", "settings": json.dumps({"url": "x", "n": 2}), "is_active": True}),
        (BARE_CONNECTOR, APART, {"credentials": "", "last_sync_at": "2026-01-01T00:00:00", "last_sync_status": "ok"}),
        (COMPANY_CONNECTOR, None, {"auto_push_events": json.dumps(["invoice.approved"]), "auto_push": True}),
        (FOREIGN_CONNECTOR, foreign, {}),
    )
    for row_id, project, values in connectors:
        name = f"DATEV {row_id[-2:]}"
        row = {"project_id": project, "name": name, "connector_type": "datev", "metadata": "{}", **values}
        await world.fill("oe_finance_connector_config", id=row_id, **row)
    logs = (
        (LOG, APART, CONNECTOR, {"warnings": json.dumps(["ä"]), "details": json.dumps({"k": {"v": 1}})}),
        (BARE_LOG, APART, BARE_CONNECTOR, {"is_dry_run": True, "finished_at": "2026-01-02T00:00:00"}),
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
        (WITH_BLOCK, APART, {"metadata": json.dumps({"einvoice": {"tr": {"profile_id": "temelfatura"}}})}),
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
        "oe_finance_invoice_item", id=ID.format(990), invoice_id=INVOICE, description="Beton", sort_order=0
    )
    await more(world)


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_finance_booking_batch_item WHERE batch_id = ANY($1)", BATCHES_IDS)
    await world.db.execute("DELETE FROM oe_finance_booking_batch WHERE id = ANY($1)", BATCHES_IDS)
    await world.db.execute("DELETE FROM oe_finance_captured_invoice WHERE id = ANY($1)", [CAPTURE, FOREIGN_CAPTURE])
    await world.db.execute("DELETE FROM oe_activity_log WHERE entity_id = ANY($1)", [CAPTURE, FOREIGN_CAPTURE])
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
        await world.db.execute(f"DELETE FROM {table} WHERE id = ANY($1) OR {column(table)} = ANY($2)", ours, ours)
    await world.db.execute("DELETE FROM oe_finance_invoice_mailbox WHERE project_id = $1", world.projects["foreign"])
    await world.clear_apart(APART)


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
    Case("snapshots, a project id that is none", EVM + "?project_id=nothing", expect=422, by="python"),
    Case("accounts of a project", ACCOUNTS + MINE, check=lambda b: b["items"][0]["account_code"] == "0999"),
    Case("accounts in use", ACCOUNTS + MINE + "&active_only=true"),
    Case("accounts of one type", ACCOUNTS + MINE + "&account_type=liability", check=total(1)),
    Case("accounts of a type that is empty text", ACCOUNTS + MINE + "&account_type=", check=total(0)),
    Case("accounts of every project", ACCOUNTS, who="admin"),
    Case("accounts of every project, not for me", ACCOUNTS, expect=400, by="python"),
    Case("accounts of a project of others", ACCOUNTS + MINE, who="stranger", expect=404),
    Case("a connector", one(CONNECTOR), check=lambda b: b["has_credentials"] is True),
    Case("a connector without credentials", one(BARE_CONNECTOR), check=lambda b: b["has_credentials"] is False),
    Case("a connector of the company", one(COMPANY_CONNECTOR), check=lambda b: b["project_id"] is None),
    Case("a connector of others", one(FOREIGN_CONNECTOR), who="stranger", expect=404),
    Case("a connector, unknown", one(UNKNOWN), expect=404, by="python"),
    Case("a sync log", log(LOG), check=lambda b: b["warnings"] == ["ä"]),
    Case("a dry run", log(BARE_LOG), check=lambda b: b["is_dry_run"] is True),
    Case("a sync log of others", log(FOREIGN_LOG), who="stranger", expect=404),
    Case("a sync log, unknown", log(UNKNOWN), expect=404, by="python"),
    Case("the scan address", INTAKE + MINE, check=lambda b: b["address"] == "scan@example.test"),
    Case("the scan address of a project of others", INTAKE + MINE, who="stranger", expect=404),
    Case("the scan address of the server", INTAKE, by="python"),
    Case("the mailbox", MAILBOX + MINE, who="manager", check=lambda b: b["has_password"] is True),
    Case("the mailbox, none saved", MAILBOX + "?project_id={mine}", who="admin", check=lambda b: b["port"] == 993),
    Case("the mailbox of a project of others", MAILBOX + MINE, who="stranger", expect=404),
    Case("the mailbox, no project", MAILBOX, who="lead", expect=422, by="python"),
    Case("Turkish fields", fields(INVOICE), check=lambda b: len(b["line_ids"]) == 1),
    Case(
        "Turkish fields of a claim",
        fields(CLAIMED),
        check=lambda b: b["tax_source"]["source_kind"] == "progress_claim",
    ),
    Case("Turkish fields with a stored block", fields(WITH_BLOCK), by="python"),
    Case("Turkish fields of an invoice of others", fields(FOREIGN_INVOICE), who="stranger", expect=404),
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
    keep("an account changed twice", {"name": "x"}, again=200),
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
    BUDGETS: BUDGETS + MINE,
    ROOT + "budgets/{budget_id}": budget(1),
    ROOT + "{invoice_id}": invoice(INVOICE),
    ROOT + "claims/{claim_id}/receivable-invoice/": claim(CLAIM),
    CONNECTORS: CONNECTORS + MINE,
    ROOT + "connectors/{config_id}/logs/": history(CONNECTOR),
    ROOT + "inbox/{capture_id}/audit": trail(CAPTURE),
}


def change(name: str, at: int, body: Any, **more_: Any) -> Case:
    return Case(name, budget(at), method="PATCH", body=body, **more_)


CASES += [
    Case("budget lines of a project", BUDGETS + MINE, check=total(3)),
    Case("budget lines of one category", BUDGETS + MINE + "&category=labor", check=total(1)),
    Case("budget lines of all my projects", BUDGETS),
    Case("budget lines of all projects", BUDGETS, who="admin"),
    Case("budget lines, somebody outside", BUDGETS, who="stranger"),
    Case("budget lines of a project of others", BUDGETS + MINE, who="stranger", expect=404),
    change("a budget line, the committed sum", 1, {"committed": "10.5"}, check=lambda b: b["committed"] == "10.50"),
    change("a budget line, category and node", 1, {"category": " site ", "wbs_id": None}),
    change("a budget line, three places", 1, {"actual": "1.005"}, by="python"),
    change("a budget line, a negative sum", 1, {"actual": "-1"}, expect=422, by="python"),
    change("a budget line, the metadata", 1, {"metadata": {"a": 1}}, by="python"),
    change("a budget line, the category of another", 0, {"category": "labor", "wbs_id": None}, by="python"),
    change("a budget line, nothing sent", 1, {}, by="python"),
    change("a budget line of others", 3, {"actual": "2"}, who="stranger", expect=404),
    change("a budget line, a viewer", 1, {"actual": "2"}, who="viewer", expect=403),
    Case("an invoice", invoice(INVOICE), check=lambda b: b["counterparty_name"] == "Bau Müller"),
    Case("an invoice without lines", invoice(WITH_BLOCK), check=lambda b: b["line_items"] == []),
    Case("an invoice of others", invoice(FOREIGN_INVOICE), who="stranger", expect=404),
    Case("an invoice, unknown", invoice(UNKNOWN), expect=404, by="python"),
    Case("the invoice of a claim", claim(CLAIM), check=lambda b: b["id"] == CLAIMED),
    Case("the invoice of a claim of others", claim(CLAIM), who="stranger", expect=404),
    Case("the invoice of no claim", claim(UNKNOWN), expect=404, by="python"),
    Case("connectors of a project", CONNECTORS + MINE, check=total(3)),
    Case("connectors of every project", CONNECTORS, who="admin"),
    Case("connectors of a project of others", CONNECTORS + MINE, who="stranger", expect=404),
    Case("sync history", history(CONNECTOR), check=total(1)),
    Case("sync history, a page past the end", history(CONNECTOR) + "?offset=5&limit=1", check=total(1)),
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
