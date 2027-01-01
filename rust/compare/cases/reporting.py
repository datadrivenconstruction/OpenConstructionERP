"""Reporting: the generated figures and reports, and the templates."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from generated.reporting import CASES as WRITTEN
from generated.reporting import ROWS
from kit import Case, World, put

ROOT = "/api/v1/reporting/"
TEMPLATES, SCHEDULED = ROOT + "templates/", ROOT + "templates/scheduled/"

TABLES = ["oe_reporting_kpi_snapshot", "oe_reporting_generated", "oe_reporting_template"]


async def seed(world: World) -> None:
    await put(world, ROWS)
    start = datetime(2026, 3, 1, 8, 0, 0, 120000, tzinfo=UTC)
    # Far ahead: the scheduler of Python moves on a schedule that is due.
    scopes = (None, "shared", "mine", "own", "foreign", "archived", None)
    for i, scope in enumerate(scopes):
        await world.add(
            "oe_reporting_template",
            name=f"{7 - i} Bericht Ü",
            name_translations=(None, json.dumps({"de": "Bericht"}), "{}", "null")[i % 4],
            report_type="cost_report",
            description=None if i % 2 else "",
            template_data=json.dumps({"sections": ["a"], "n": i}),
            is_system=i == 0,
            created_by=None if i % 2 else world.people["ann"],
            metadata="{}",
            schedule_cron=None if i == 6 else "0 8 * * 1",
            recipients=json.dumps(["a@example.test"] if i % 2 else []),
            is_scheduled=i != 6,
            last_run_at=None if i % 2 else "2026-03-01T08:00:00",
            next_run_at=None if i == 0 else f"2099-04-0{i}T08:00:00",
            project_id_scope=world.projects[scope] if scope else None,
            created_at=start + timedelta(seconds=i),
            updated_at=start + timedelta(seconds=i),
        )


def ours(case: Case) -> Case:
    """Rust refuses a foreign record itself, with the words Python uses."""
    return replace(case, by="rust") if case.name.endswith("a row of a foreign project") else case


EMPTY = [Case("templates, no rows", TEMPLATES), Case("scheduled, no rows", SCHEDULED)]

CASES = [
    *map(ours, WRITTEN),
    Case("templates", TEMPLATES, check=lambda b: len(b) == 7),
    Case("templates, one page", TEMPLATES + "?limit=2&offset=1", check=lambda b: len(b) == 2),
    Case("templates, past the end", TEMPLATES + "?offset=99", check=lambda b: b == []),
    Case("templates, limit too high", TEMPLATES + "?limit=101", expect=422, by="python"),
    Case("templates, no permission", TEMPLATES, who="nobody", expect=403),
    Case("scheduled, someone's own", SCHEDULED, check=lambda b: len(b) == 2),
    Case("scheduled, owner of two", SCHEDULED, who="lead", check=lambda b: len(b) == 3),
    Case("scheduled, administrator", SCHEDULED, who="admin", check=lambda b: len(b) == 6),
    Case("scheduled, no token", SCHEDULED, who=None, expect=401),
]


APART = "8a6f0000-0000-4000-8000-000000000940"
VENDOR = "8a6f0000-0000-4000-8000-{:012}"
RETAINAGE = "/api/v1/reporting/po-retainage-reconciliation/"
YEAR = "&period_start=2026-01-01&period_end=2026-12-31"
QUERY = {RETAINAGE: YEAR}
HELD = RETAINAGE + "?project_id={retain}"


async def arrive(world: World) -> None:
    """Purchase orders in a project apart, and the vendors they name."""
    await world.project_apart(APART)
    del world.objects["shared"]
    world.objects["retain"] = APART
    names: list[dict[str, str | None]] = [
        {"company_name": "  Stahl GmbH  ", "first_name": "Eva"},
        {"company_name": "  ", "first_name": " Jo ", "last_name": "Li "},
        {"legal_name": "Beton AG"},
        {"primary_email": " a@example.test "},
    ]
    for at, name in enumerate(names):
        await world.fill("oe_contacts_contact", id=VENDOR.format(at + 941), contact_type="supplier", **name)
    orders = (
        ("2026-03-01", "1000.00", "5.00", "0", "EUR", 0),
        ("2026-03-02", "333.333", "2.50", "100", "EUR", 1),
        ("2026-04-01", "80", "10.00", "8.0000", "CHF", 2),
        ("2026-04-02", "0", "10.00", "5", "CHF", 3),
        ("2026-05-01", "12.345", "3.33", "", "", None),
        ("2027-01-01", "500", "5.00", "0", "EUR", 0),
        ("2026-06-01", "500", "0.00", "0", "EUR", 0),
        (None, "500", "5.00", "0", "EUR", 0),
    )
    for at, (issued, total, percent, released, currency, vendor) in enumerate(orders):
        await world.fill(
            "oe_procurement_po",
            project_id=APART,
            po_number=f"PO-{at}",
            po_type="standard",
            status="issued",
            issue_date=issued,
            amount_total=total,
            retention_percent=Decimal(percent),
            retainage_released_amount=released,
            currency_code=currency,
            vendor_contact_id=None if vendor is None else VENDOR.format(vendor + 941),
        )


async def leave(world: World) -> None:
    world.objects.pop("retain", None)
    await world.clear_apart(APART, "oe_procurement_po")
    for at in range(4):
        await world.db.execute("DELETE FROM oe_contacts_contact WHERE id = $1", VENDOR.format(at + 941))


CASES += [
    Case(
        "retainage of a year",
        HELD + YEAR,
        check=lambda b: len(b["po_rows"]) == 5 and b["summary"]["mixed_currency"] is True,
    ),
    Case(
        "retainage of one currency",
        HELD + "&period_start=2026-03-01&period_end=2026-03-31",
        check=lambda b: b["summary"]["currency"] == "EUR" and b["po_rows"][0]["vendor_name"] == "Stahl GmbH",
    ),
    Case("retainage of an empty period", HELD + "&period_start=2025-01-01&period_end=2025-01-31"),
    Case("retainage, one day", HELD + "&period_start=2026-04-01&period_end=2026-04-01"),
    Case("retainage of a project of others", HELD + YEAR, who="stranger", expect=404),
    Case(
        "retainage, inverted period", HELD + "&period_start=2026-02-01&period_end=2026-01-01", expect=422, by="python"
    ),
    Case("retainage, no such day", HELD + "&period_start=2026-02-30&period_end=2026-03-01", expect=422, by="python"),
    Case("retainage, no period", HELD, expect=422, by="python"),
]

# -- publish_report, unpublish_report, delete_report ---------------------------------------------

REPORTS = "oe_reporting_generated"
DRAFT, OUT, THEIRS = (f"4e900000-0000-4000-8000-0000000000{n:02}" for n in (1, 2, 3))
_read_seed = seed


async def seed(world: World) -> None:  # noqa: F811
    await _read_seed(world)
    released = datetime(2026, 4, 1, tzinfo=UTC)
    for id, project, at in ((DRAFT, "shared", None), (OUT, "shared", released), (THEIRS, "foreign", None)):
        await world.add(
            REPORTS, id=id, project_id=world.projects[project], report_type="cost_report", title="W",
            generated_at="2026-03-01T08:00:00", format="pdf", metadata="{}", published_at=at,
            published_by=world.people["ben"] if at else None,
        )  # fmt: skip


ONE_REPORT = ROOT + "reports/{report_id}"
PUBLISH, UNPUBLISH = ONE_REPORT + "/publish", ONE_REPORT + "/unpublish"
BASE = {
    "DELETE " + ONE_REPORT: ROOT + "reports/" + DRAFT,
    "POST " + PUBLISH: f"{ROOT}reports/{DRAFT}/publish",
    "POST " + UNPUBLISH: f"{ROOT}reports/{OUT}/unpublish",
}
CHANGED = {f"UPDATE {REPORTS}": 1}


def act(name: str, id: str, what: str, expect: int = 200, **how: Any) -> Case:
    path = f"{ROOT}reports/{id}" + (f"/{what}" if what else "")
    how.setdefault("who", "manager")
    if expect not in (200, 204):
        how.setdefault("leaves", {})
    return Case(name, path, method="POST" if what else "DELETE", expect=expect, **how)


CASES = [
    *CASES,
    act("a report released", DRAFT, "publish", leaves=CHANGED),
    act("released already", OUT, "publish", leaves={}),
    act("a report taken back", OUT, "unpublish", leaves=CHANGED),
    act("not released", DRAFT, "unpublish", leaves={}),
    act("a report deleted", DRAFT, "", 204, leaves={f"DELETE {REPORTS}": 1}),
    act("released by an editor", DRAFT, "publish", 403, who="ann"),
    *(
        act(f"a foreign report, {what or 'delete'}", THEIRS, what, 404, who="ann" if not what else "lead")
        for what in ("publish", "unpublish")
    ),
    act("a foreign report deleted", THEIRS, "", 404, who="lead"),
    act("an unknown report", "4e900000-0000-4000-8000-000000000099", "publish", 404, by="python"),
    act("released twice", DRAFT, "publish", again=200),
    act("released at once", DRAFT, "publish", together=4),
    act("deleted twice", DRAFT, "", 204, again=404),
    act("deleted at once", DRAFT, "", 0, together=4, statuses=(204, 404), leaves={f"DELETE {REPORTS}": 1}),
]


async def fresh(world: World) -> None:
    """A snapshot no day makes stale."""
    await world.db.execute(
        "INSERT INTO oe_reporting_kpi_snapshot SELECT (json_populate_record(t, json_build_object('id', "
        "gen_random_uuid()::text, 'project_id', $1::text, 'snapshot_date', '2999-01-01'))).* "
        "FROM oe_reporting_kpi_snapshot t LIMIT 1 ON CONFLICT DO NOTHING",
        world.projects["shared"],
    )


LATEST = "/api/v1/reporting/kpi/?project_id={shared}"
CASES += [
    Case("latest figures", LATEST, before=fresh),
    Case("latest figures, viewer", LATEST, before=fresh, who="viewer"),
    Case("latest figures, stranger", LATEST, who="stranger", expect=404),
    Case("latest figures, a role without the permission", LATEST, who="field_worker", expect=403),
    Case("latest figures, no project", "/api/v1/reporting/kpi/", expect=422, by="python"),
]
