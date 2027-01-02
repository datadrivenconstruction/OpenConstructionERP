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

#: The templates of the seed: without a schedule, of the shared project, of a foreign one.
TEMPLATE = "4e900000-0000-4000-8000-0000000001{:02}"
OPEN, SCOPED, TAKEN = TEMPLATE.format(6), TEMPLATE.format(1), TEMPLATE.format(4)

TABLES = ["oe_reporting_kpi_snapshot", "oe_reporting_generated", "oe_reporting_template"]


async def seed(world: World) -> None:
    await put(world, ROWS)
    start = datetime(2026, 3, 1, 8, 0, 0, 120000, tzinfo=UTC)
    # Far ahead: the scheduler of Python moves on a schedule that is due.
    scopes = (None, "shared", "mine", "own", "foreign", "archived", None)
    for i, scope in enumerate(scopes):
        await world.add(
            "oe_reporting_template",
            id=TEMPLATE.format(i),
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

# -- create_kpi_snapshot, create_template, schedule_template -------------------------------------

SNAPSHOT, PLAN = ROOT + "kpi/snapshot/", TEMPLATES + "{}/schedule/"
ABSENT = "4e900000-0000-4000-8000-000000000099"
_report_seed = seed


async def seed(world: World) -> None:  # noqa: F811
    await _report_seed(world)
    await world.add(
        "oe_reporting_kpi_snapshot", project_id=world.projects["mine"], snapshot_date="2026-02-03", cpi="1.02",
        open_defects=3, open_observations=0, open_rfis=1, open_submittals=0, metadata='{"a": 1}',
    )  # fmt: skip


BODY = {
    "POST " + SNAPSHOT: {"project_id": "{shared}", "snapshot_date": "2026-02-04"},
    "POST " + TEMPLATES: {"name": "Monthly", "report_type": "cost_report"},
    "POST " + PLAN.format("{template_id}"): {"schedule_cron": "0 9 1 1 *"},
}
TOLD = {"INSERT oe_integrations_delivery": 1, "UPDATE oe_integrations_delivery": 1}
FIGURES = {
    "project_id": "{mine}",
    "snapshot_date": " 2026-02-05 ",
    "cpi": "0.98",
    "spi": "",
    "budget_consumed_pct": "41.5",
    "open_defects": -2,
    "open_observations": 4,
    "schedule_progress_pct": None,
    "open_rfis": 7,
    "open_submittals": 2147483647,
    "risk_score_avg": "3.1",
    "metadata": {"b": [1, None], "a": "\u00fc"},
}


def post(name: str, path: str, body: Any, expect: int = 201, **how: Any) -> Case:
    if expect >= 400:
        how.setdefault("leaves", {})
    return Case(name, path, method="POST", body=body, expect=expect, **how)


def figures(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    body = {"project_id": "{mine}", "snapshot_date": "2026-02-03"} | body
    return post(f"figures {name}", SNAPSHOT, body, expect, **how)


def named(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    if expect == 201 and "together" not in how:
        how.setdefault("leaves", TOLD | {"INSERT oe_reporting_template": 1})
    body = {"name": "Monthly", "report_type": "cost_report"} | body
    return post(f"template {name}", TEMPLATES, body, expect, **how)


def plan(name: str, id: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    if expect == 200:
        how.setdefault("leaves", TOLD | {"UPDATE oe_reporting_template": 1})
    return post(f"schedule {name}", PLAN.format(id), body, expect, **{"who": "manager"} | how)


NEW_DAY = TOLD | {"INSERT oe_reporting_kpi_snapshot": 1}
SAME_DAY = TOLD | {"UPDATE oe_reporting_kpi_snapshot": 1}
CASES += [
    figures("of a new day", FIGURES, leaves=NEW_DAY, check=lambda b: b["snapshot_date"] == "2026-02-05"),
    figures("of a new day, defaults", {"snapshot_date": ""}, leaves=NEW_DAY, check=lambda b: b["metadata"] == {}),
    figures("of a day that has some", {"cpi": "1"}, leaves=SAME_DAY, check=lambda b: b["open_defects"] == 0),
    figures("as they are", {"cpi": "1.02", "open_defects": 3, "open_rfis": 1, "metadata": {"a": 1}}, leaves=TOLD),
    figures("with other notes", {"cpi": "1.02", "open_defects": 3, "open_rfis": 1}, leaves=SAME_DAY),
    figures("sent twice", {"snapshot_date": "2026-02-06"}, leaves=NEW_DAY | {name: 2 * count for name, count in TOLD.items()}, again=201),
    figures("without a day", {"snapshot_date": None}, 422, by="python"),
    figures("with a long text", {"cpi": "1" * 21}, 422, by="python"),
    figures("without a count", {"open_rfis": None}, 422, by="python"),
    figures("with half a count", {"open_rfis": 1.5}, 422, by="python"),
    figures("of a project of others", {"project_id": "{foreign}"}, 404, who="stranger"),
    figures("without the right", {"project_id": "{shared}"}, 403, who="viewer"),
    named("made", {}, check=lambda b: b["recipients"] == [] and not b["is_scheduled"]),
    named(
        "with everything",
        {
            "name": " <b>Cost</b> & 'risk' ",
            "description": 'a < b <script src="x">"q"</script>\n> c',
            "name_translations": {"fr": "Co\u00fbts", "de": ""},
            "template_data": {"z": {"y": 1, "x": None}, "a": [1.5]},
            "metadata": {"b": 1, "a": 2},
        },
        check=lambda b: b["name"] == "Cost &amp; &#x27;risk&#x27;",
    ),
    named("of tags alone", {"name": "<i></i>", "description": " "}, check=lambda b: b["name"] == ""),
    named("without translations", {"name_translations": None, "description": None}),
    named("that outgrows its column", {"name": "&" * 200}, 0, by="python"),
    named("of no such type", {"report_type": "other"}, 422, by="python"),
    named("without a name", {"name": " "}, 422, by="python"),
    named("with numbers for words", {"name_translations": {"de": 1}}, 422, by="python"),
    named("without the right", {}, 403, who="viewer"),
    plan(
        "set",
        OPEN,
        {"schedule_cron": " 0 9 1 1 * ", "recipients": [" b@example.test ", ""], "project_id_scope": "{shared}"},
        check=lambda b: b["next_run_at"].endswith("-01-01T09:00:00Z") and b["recipients"] == ["b@example.test", ""],
    ),
    *(
        plan(f"of {cron}", OPEN, {"schedule_cron": cron}, check=lambda b: b["is_scheduled"])
        for cron in (
            "0 0 29 2 *",
            "5,10 7-8 1 3 *",
            "30 */6 15 6 *",
            "0 0 1 2 0",
            "0 0 1-31 2 0",
            "59 23 31 12 *",
            "0 0 * 2 1-5",
            "*/20 4 2,3 1,7 *",
        )
    ),
    plan(
        "paused", SCOPED, {"schedule_cron": "0 9 1 1 *", "is_scheduled": False}, check=lambda b: not b["is_scheduled"]
    ),
    plan("taken away", SCOPED, {}, check=lambda b: b["next_run_at"] is None and b["project_id_scope"] is None),
    plan("taken away where there is none", OPEN, {}, leaves={"UPDATE oe_reporting_template": 1} | TOLD),
    *(
        plan(f"refused: {cron or 'nothing'}", OPEN, {"schedule_cron": cron}, 400, by="python")
        for cron in ("", "0 9 * *", "61 * * * *", "5-1 * * * *", "*/0 * * * *", "0 9 * * MON", "0 0 30 2 *")
    ),
    plan("of an unknown template", ABSENT, {"schedule_cron": "0 9 1 1 *"}, 404),
    plan("of a foreign project", TAKEN, {"schedule_cron": None}, 404, who="stranger"),
    plan("moved to a foreign project", OPEN, {"project_id_scope": "{foreign}"}, 404, who="stranger"),
    plan("without the right", OPEN, {}, 403, who="ann"),
    plan("with a bad recipient", OPEN, {"recipients": [1]}, 422, by="python"),
]
