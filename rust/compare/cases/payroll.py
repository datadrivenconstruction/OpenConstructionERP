"""Cases for payroll: a batch with its payslips, its hours beside the site records, and the periods of a project."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import shipped
from kit import Case, World

API = "/api/v1/payroll/"
BATCH = f"{API}batches/"
DASHBOARD = f"{API}dashboard/"
ID = "9a7e0000-0000-4000-8000-{:012}"
APART = ID.format(9000)
FULL, FOREIGN, BARE, ODD, UNKNOWN = (ID.format(i) for i in range(1, 6))
SMITH, DIGGER = ID.format(50), ID.format(51)
START = datetime(2026, 3, 1, tzinfo=UTC)
DAY = date(2026, 3, 2)

TABLES = [
    "oe_payroll_batch", "oe_payroll_entry", "oe_payroll_deduction", "oe_payroll_period",
]  # fmt: skip


async def seed(world: World) -> None:
    ben = world.people["ben"]
    await batch(world, FOREIGN, world.projects["foreign"], "2026-03-01", "2026-03-07")
    await entry(world, FOREIGN, 90, "fremd", "2026-03-02", "8")
    for at, (project, month, state, extra) in enumerate(
        (
            ("mine", 1, "exported", {}),
            ("mine", 3, "open", {"flags": {"b": True, "a": 1}, "totals_by_type": {"regular": "7.50"}}),
            ("mine", 2, "exported", {"flags": None}),
            ("foreign", 4, "locked", {}),
            ("own", 5, "open", {"flags": [], "totals_by_type": {}}),
        )
    ):
        await world.add(
            "oe_payroll_period", id=ID.format(400 + at), project_id=world.projects[project], label=f"März {at}",
            period_start=date(2026, month, 1), period_end=date(2026, month, 28), country="DE", rule_profile="neutral",
            status=state, currency="EUR", total_hours=Decimal("160"), total_gross=Decimal("1234.5"),
            total_burden=Decimal(0), metadata=json.dumps(extra), created_by=ben,
        )  # fmt: skip


async def batch(world: World, key: str, project: Any, first: str | None, last: str | None, **more: Any) -> None:
    await world.add(
        "oe_payroll_batch", id=key, project_id=project, period_label="KW 10", period_start=first, period_end=last,
        **{
            "status": "draft", "currency": "EUR", "total_hours": "0", "total_amount": "0", "total_deductions": "0",
            "total_net": "0", "entry_count": 0, "notes": "", "metadata": "{}", **more,
        },
    )  # fmt: skip


async def entry(world: World, of: str, number: int, worker: str, day: str | None, hours: str, **more: Any) -> None:
    await world.add(
        "oe_payroll_entry", id=ID.format(100 + number), batch_id=of, worker=worker, work_date=day, hours=hours,
        **{
            "rate": "20.00", "amount": "150.00", "net_amount": "150.00", "currency": "EUR", "source": "fieldreport",
            "metadata": "{}", **more,
        },
    )  # fmt: skip


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    ann = world.people["ann"]
    for key, name in ((SMITH, "Müller"), (DIGGER, "Schmidt")):
        await world.fill("oe_resources_resource", id=key, name=name, resource_type="person", status="active")
    await batch(
        world, FULL, APART, "2026-03-02", "2026-03-06", status="posted", total_hours="24.5", total_amount="450.00",
        entry_count=5, notes="Prüfung", created_by=ann, submitted_at=START, submitted_by=ann,
        approved_at=START + timedelta(hours=1, microseconds=5), approved_by=ann, posted_at=START, posted_by=ann,
        gl_transaction_ref="GL-1", metadata=json.dumps({"z": 1, "a": [None, 0.5]}),
    )  # fmt: skip
    await batch(world, BARE, APART, None, "", currency="")
    await batch(world, ODD, APART, "20260302", None)
    # Two entries of one person and day, a trade, an entry without a day, and hours that are no number.
    await entry(world, FULL, 1, "Müller", "2026-03-02", "4.25", resource_id=SMITH)
    await entry(world, FULL, 2, "Müller, spät", "2026-03-02", "3.755", resource_id=SMITH)
    await entry(world, FULL, 3, "carpenter", "2026-03-03", "8")
    await entry(world, FULL, 4, "labour", None, "tbd")
    await entry(world, FULL, 5, "nobody", "2026-03-04", "0.004")
    for at, (of, order, label) in enumerate(((101, 2, "Steuer"), (101, 1, "Rente"), (103, 0, "Kasse"))):
        await world.add(
            "oe_payroll_deduction", id=ID.format(200 + at), entry_id=ID.format(of), label=label, deduction_type="tax",
            mode="percentage", value="10", base_amount="150.00", amount="15.00", currency="EUR", ordinal=order,
            metadata="{}",
        )  # fmt: skip
    for at, project in enumerate((APART, world.projects["foreign"])):
        report, diary = ID.format(300 + at), ID.format(310 + at)
        await world.fill("oe_fieldreports_report", id=report, project_id=project, report_date=DAY, status="approved")
        await world.fill(
            "oe_fieldreports_report", id=ID.format(330 + at), project_id=project, report_date=DAY - timedelta(days=9)
        )
        for of, trade, worked, extra, metadata in (
            (report, "carpenter", "7.5", "1", {}),
            (report, "carpenter", "2", "-3", {"cost_rate": 12.5, "currency": "eur"}),
            (report, "", "1.5", "x", None),
            (report, "Müller", "9", "0", {"resource_id": SMITH}),
            (report, "Schmidt", "6", "0", {"resource_id": DIGGER}),
            (report, "idle", "0", "0", {}),
            (ID.format(330 + at), "carpenter", "5", "0", {}),
        ):
            await world.fill(
                "oe_fieldreports_workforce", field_report_id=of, worker_type=trade, headcount=2, hours_worked=worked,
                overtime_hours=extra, metadata=json.dumps(metadata),
            )  # fmt: skip
        await world.fill(
            "oe_field_diary_entry", id=diary, project_id=project, author_id=ann, entry_date="2026-03-03", status="draft"
        )
        for kind, worked in (("work", Decimal("2.5")), ("delay", Decimal(4)), ("inspection", None)):
            await world.fill("oe_field_diary_activity", entry_id=diary, activity_type=kind, hours=worked)
        for number, state in ((0, "approved"), (4, "draft")):
            key = ID.format(320 + at + number)
            await world.fill(
                "oe_field_time_timesheet", id=key, project_id=project, reference=key[-4:], date=DAY, status=state
            )
            await world.fill("oe_field_time_line", timesheet_id=key, resource_id=SMITH, hours=Decimal("8.0050"))


async def leave(world: World) -> None:
    foreign, tables = world.projects["foreign"], (
        "oe_fieldreports_report", "oe_field_diary_entry", "oe_field_time_timesheet",
    )  # fmt: skip
    for table in tables:
        await world.db.execute(f"DELETE FROM {table} WHERE project_id = $1", foreign)  # noqa: S608
    await world.clear_apart(APART, *tables, "oe_payroll_batch")
    await world.db.execute("DELETE FROM oe_resources_resource WHERE id = ANY($1)", [SMITH, DIGGER])


def agreed(body: Any) -> bool:
    rows = {(row["worker_key"], row["work_date"]): row for row in body["rows"]}
    smith = rows["Müller, spät", "2026-03-02"]
    return (
        (smith["batch_hours"], smith["source_hours"], smith["matched"]) == ("8.00", "8.00", True)
        and rows["carpenter", "2026-03-02"]["source_hours"] == "10.50"
        and rows["nobody", "2026-03-04"]["matched"]
        and not body["balanced"]
    )


def newest(body: Any) -> bool:
    return (
        list(body["by_status"].items()) == [("open", 1), ("exported", 2)]
        and list(body["latest"]["flags"]) == ["b", "a"]
        and body["latest_totals_by_type"] == {"regular": "7.50"}
    )


EMPTY = [
    Case("no batch", BATCH + FULL, expect=404, by="python"),
    Case("no period", f"{DASHBOARD}?project_id={{shared}}", check=lambda body: body["latest"] is None),
]

CASES = [
    Case(
        "a batch",
        BATCH + FULL,
        check=lambda body: [len(row["deductions"]) for row in body["entries"]] == [2, 0, 1, 0, 0],
    ),
    Case("a batch without entries", BATCH + BARE, check=lambda body: body["entries"] == []),
    Case("the hours of a batch", f"{BATCH}{FULL}/reconcile/", check=agreed),
    Case(
        "a batch over all days",
        f"{BATCH}{BARE}/reconcile/",
        check=lambda body: body["source_total_hours"] == "33.50" and body["batch_total_hours"] == "0.00",
    ),
    Case("a period in another spelling", f"{BATCH}{ODD}/reconcile/", by="python"),
    *[
        Case(f"{key} by {who}", f"{BATCH}{key}{tail}", who=who, expect=404, by=by)
        for tail in ("", "/reconcile/")
        for key, who, by in ((FOREIGN, "ann", "rust"), (FULL, "stranger", "rust"), (UNKNOWN, "admin", "python"))
    ],
    Case("the periods of a project", f"{DASHBOARD}?project_id={{own}}", who="lead"),
    Case(
        "the periods by their state",
        f"{DASHBOARD}?project_id={{foreign}}",
        who="ben",
        check=lambda body: body["by_status"] == {"locked": 1} and body["latest"]["flags"] == {},
    ),
    Case("the periods of an own project", f"{DASHBOARD}?project_id={{mine}}", check=newest),
    Case("the periods of a foreign project", f"{DASHBOARD}?project_id={{foreign}}", expect=404),
    Case("the periods of no project", DASHBOARD, who="admin", by="python"),
]
CASES += shipped.cases("/api/v1/payroll/rule-profiles/", who="manager")
