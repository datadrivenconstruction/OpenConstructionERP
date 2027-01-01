"""Cases for payroll: a batch with its payslips, its hours beside the site records, and the periods of a project."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import shipped
from kit import Case, Reader, World

API = "/api/v1/payroll/"
BATCH = f"{API}batches/"
DASHBOARD = f"{API}dashboard/"
ID = "9a7e0000-0000-4000-8000-{:012}"
APART = ID.format(9000)
FULL, FOREIGN, BARE, ODD, UNKNOWN = (ID.format(i) for i in range(1, 6))
DRAFT, FOREIGN_DRAFT, APPROVED = (ID.format(i) for i in range(6, 9))
#: Payslips and their deductions in the shared project.
PAID, CLAMPED, ELSEWHERE = (ID.format(100 + i) for i in (61, 62, 70))
WEEKLY = ID.format(405)
SMITH, DIGGER = ID.format(50), ID.format(51)
#: A project with the hours of its site on the budget, and one whose budget is empty.
SITE, FRESH = ID.format(9001), ID.format(9002)
ON_SITE, UNSPLIT, PAYING, TWICE, NO_CURRENCY, NO_LEDGER, ENTERED, VOID, NOWHERE = (ID.format(i) for i in range(20, 29))
CLOSED, UNPRICED, NO_BASE, PLAIN, GERMAN_PAY, AUSTRALIAN_PAY, EMIRATI_PAY, AMERICAN_PAY, WITH_HOLIDAYS = (
    ID.format(i) for i in range(30, 39)
)
STEPS = "9a7e0001-0000-4000-8000-{:012}"
START = datetime(2026, 3, 1, tzinfo=UTC)
DAY = date(2026, 3, 2)

TABLES = [
    "oe_payroll_batch", "oe_payroll_entry", "oe_payroll_deduction", "oe_payroll_period", "oe_payroll_period_line",
    "oe_payroll_period_event", "oe_certpay_week",
]  # fmt: skip


async def seed(world: World) -> None:
    ben = world.people["ben"]
    await drafts(world)
    await weekly(world)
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


async def drafts(world: World) -> None:
    """Batches whose payslips can still be changed, and one that is approved."""
    shared = world.projects["shared"]
    for key, project, state, first in (
        (DRAFT, shared, "draft", 60),
        (APPROVED, shared, "approved", 70),
        (FOREIGN_DRAFT, world.projects["foreign"], "draft", 80),
    ):
        await batch(world, key, project, "2026-03-02", "2026-03-06", status=state, total_amount="250.00", entry_count=3)
        await entry(world, key, first, "untouched", "2026-03-02", "8")
        await entry(world, key, first + 1, "paid", "2026-03-03", "8", net_amount="124.99")
        await entry(world, key, first + 2, "clamped", "2026-03-04", "8", amount="80", net_amount="0.00")
    for number, of, amount in (
        (60, 161, "15.005"),
        (61, 161, "10.00"),
        (62, 161, "tbd"),
        (63, 162, "100"),
        (64, 162, "90"),
        (70, 171, "5.00"),
        (80, 181, "5.00"),
    ):
        await world.add(
            "oe_payroll_deduction", id=ID.format(200 + number), entry_id=ID.format(of), label=f"line {number}",
            deduction_type="tax", mode="fixed", value=amount, base_amount="0", amount=amount, currency="EUR",
            ordinal=number, metadata="{}",
        )  # fmt: skip


async def weekly(world: World) -> None:
    """A period with something for every rule, its events and its certified weeks."""
    ann, own = world.people["ann"], world.projects["own"]
    breaches = [
        {"employee_id": SMITH, "employee": "Müller", "scope": "week", "period": "2026-W23", "hours": "61.50",
         "limit": "60"},
    ]  # fmt: skip
    extra = {
        "flags": {"prevailing_wage": True}, "totals_by_type": {"regular": "7.50"}, "max_hours_breaches": breaches,
    }  # fmt: skip
    await world.add(
        "oe_payroll_period", id=WEEKLY, project_id=own, label="Juni", period_start=date(2026, 6, 1),
        period_end=date(2026, 6, 7), country="US", rule_profile="neutral", status="exported", currency="USD",
        total_hours=Decimal("10"), total_gross=Decimal("0"), total_burden=Decimal(0), metadata=json.dumps(extra),
        locked_at=START, locked_by=ann, exported_at=START + timedelta(microseconds=70), posted_ref="P-1",
    )  # fmt: skip
    for at, (name, code, kind, hours, rate, approved) in enumerate(
        (
            ("Müller", "", "regular", "8", "20.1234", False),
            ("Müller", " ", "overtime", "2.5", "20.1234", False),
            ("Müller", "A1", "overtime_weekly", "1", "20", True),
            ("Schmidt", "A1", "regular", "8", "0", False),
            ("Schmidt", "A1", "overtime", "0", "0", False),
            ("Weber", "", "per_diem", "0", "0", False),
        )
    ):
        await world.add(
            "oe_payroll_period_line", id=ID.format(500 + at), period_id=WEEKLY, employee_id=SMITH if at < 3 else None,
            employee_number=f"N{at}", employee_name=name, work_date=date(2026, 6, 1 + at), cost_code=code,
            pay_type=kind, hours=Decimal(hours), rate=Decimal(rate), multiplier=Decimal("1.25"),
            amount=Decimal("1.5"), overtime_approved=approved, source_refs="[]",
        )  # fmt: skip
    for at, (action, reason, actor) in enumerate((("build", "", ann), ("lock", "fertig", None))):
        await world.add(
            "oe_payroll_period_event", id=ID.format(520 + at), period_id=WEEKLY, action=action, reason=reason,
            actor_id=actor, details=json.dumps({"lines": at, "a": None}), created_at=START + timedelta(hours=at),
        )  # fmt: skip
    for at, day in enumerate(("2026-05-31", "2026-06-07", "2026-06-08")):
        await world.fill(
            "oe_certpay_week", id=ID.format(530 + at), project_id=own, week_ending=day, payroll_number=f"{at}"
        )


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
    for project in (SITE, FRESH):
        await world.project_apart(project)
        await world.db.execute("UPDATE oe_projects_project SET currency = 'EUR' WHERE id = $1", project)
    await world.project_apart(APART)
    ann = world.people["ann"]
    for key, name in ((SMITH, "Müller"), (DIGGER, "Schmidt")):
        await world.fill("oe_resources_resource", id=key, code=key, name=name, resource_type="person", status="active")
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
    await steps(world)
    await costed(world)
    await worked(world)


async def steps(world: World) -> None:
    """A batch and a period in every state a step starts from, in each project, and with nothing to pay."""
    places = [name for name in world.projects if name != "mine"]
    for at, name in enumerate(places):
        project = APART if name == "shared" else world.projects[name]
        for state, label in enumerate(("draft", "submitted", "approved")):
            key = STEPS.format(at * 10 + state)
            await batch(world, key, project, "2026-01-05", "2026-01-09", status=label)
            world.objects[f"w_{label}_{name}"] = key
        for state, label in enumerate(("open", "locked")):
            key = STEPS.format(at * 10 + 5 + state)
            await period(world, key, project, date(2026, 1, 5), date(2026, 1, 9), status=label)
            world.objects[f"w_{label}_{name}"] = key


async def period(world: World, key: str, project: Any, first: date, last: date, **more: Any) -> None:
    await world.add(
        "oe_payroll_period", id=key, project_id=project, period_start=first, period_end=last,
        **{
            "label": "KW 2", "country": "", "rule_profile": "neutral", "status": "open", "currency": "EUR",
            "total_hours": Decimal(0), "total_gross": Decimal(0), "total_burden": Decimal(0), "metadata": "{}", **more,
        },
    )  # fmt: skip


async def costed(world: World) -> None:
    """Batches and periods whose cost goes on the budget, one project with the hours of the site on it already."""
    await world.db.execute(
        "UPDATE oe_resources_resource SET default_cost_rate = 25, currency = 'EUR', metadata = $2 WHERE id = $1",
        SMITH, '{"personnel_number": "P-7"}',
    )  # fmt: skip
    await world.db.execute("UPDATE oe_resources_resource SET default_cost_rate = 31.25 WHERE id = $1", DIGGER)
    report, older = (ID.format(1900 + at) for at in range(2))
    shares = {"date": "2026-04-06", "workers": {SMITH: "160.00"}, "unnamed": "80.00"}
    held = {
        "kind": "labour_actuals_auto",
        "applied_events": [f"{report}:approved", f"{older}:approved"],
        "applied_amounts": {f"{report}:approved": "240.00", f"{older}:approved": "100.00"},
        "applied_rows": {f"{report}:approved": shares},
    }
    await world.fill(
        "oe_costmodel_budget_line", id=ID.format(1910), project_id=SITE, category="labor", currency="EUR",
        actual_amount="340.00", metadata=json.dumps(held),
    )  # fmt: skip
    for at, (day, person, of, hours) in enumerate(
        (("2026-04-06", SMITH, report, "8"), ("2026-04-07", DIGGER, older, "2"), ("2026-04-09", DIGGER, older, "3"))
    ):
        await world.fill(
            "oe_costmodel_labour_worker_day", id=ID.format(1920 + at), project_id=SITE, work_date=day,
            resource_id=person, source_module="fieldreports", source_ref=of, hours=Decimal(hours),
        )  # fmt: skip

    await batch(world, ON_SITE, SITE, "2026-04-06", "2026-04-10", currency=" eur")
    for at, (who, day, hours, more) in enumerate(
        (
            ("Müller", "2026-04-06", "8", {"resource_id": SMITH}),
            ("Schmidt", "2026-04-07", "0", {"resource_id": DIGGER}),
            ("Müller", "2026-04-08", "5.5", {"resource_id": SMITH}),
            ("Müller, spät", "2026-04-08", "2", {"resource_id": SMITH}),
            ("carpenter", "2026-04-06", "4", {}),
            ("labour", None, "4", {"amount": "tbd"}),
        )
    ):
        await entry(world, ON_SITE, 1000 + at, who, day, hours, **more)
    for at, (key, state, more, worker, day) in enumerate(
        (
            (UNSPLIT, "submitted", {"total_amount": "99.995"}, None, None),
            (PAYING, "approved", {}, "carpenter", "2026-04-13"),
            (TWICE, "draft", {}, "carpenter", "2026-04-13"),
            (NO_CURRENCY, "draft", {"currency": ""}, "mason", "2026-04-14"),
            (NO_LEDGER, "approved", {"currency": " "}, "mason", "2026-04-15"),
            (ENTERED, "approved", {"period_label": ""}, "mason", "2026-04-16"),
            (VOID, "void", {}, "mason", "2026-04-17"),
        )
    ):
        await batch(world, key, FRESH, "2026-04-13", "2026-04-17", status=state, **more)
        if worker:
            await entry(world, key, 1100 + at, worker, day, "8")
    await batch(world, NOWHERE, APART, "2026-04-13", "2026-04-17", total_amount="5")
    await world.fill(
        "oe_finance_ledger", id=ID.format(1930), project_id=FRESH, transaction_ref=f"PAYROLL-{ENTERED}",
        account_code="5000", debit_amount=Decimal(150), currency_code="EUR", posted_at="2026-04-20",
    )  # fmt: skip

    april = date(2026, 4, 6), date(2026, 4, 12)
    paid = {"status": "exported", "total_gross": Decimal("500.50"), "total_burden": Decimal("49.50")}
    await period(world, CLOSED, SITE, *april, exported_at=START, locked_at=START, locked_by=world.people["ann"], **paid)
    await period(world, UNPRICED, FRESH, *april, **paid | {"currency": ""})
    await period(world, NO_BASE, APART, *april, **paid)
    for at, (who, person, day, kind, hours) in enumerate(
        (
            ("Müller", SMITH, 6, "regular", "8"),
            ("Müller", SMITH, 6, "overtime", "1.5"),
            ("Müller", SMITH, 10, "night_premium", "3"),
            ("Schmidt", DIGGER, 9, "sunday", "4"),
            ("somebody", None, 6, "regular", "8"),
        )
    ):
        await world.add(
            "oe_payroll_period_line", id=ID.format(1940 + at), period_id=CLOSED, employee_id=person, employee_number="",
            employee_name=who, work_date=date(2026, 4, day), cost_code="A1", pay_type=kind, hours=Decimal(hours),
            rate=Decimal(20), multiplier=Decimal(1), amount=Decimal(100), overtime_approved=True, source_refs="[]",
        )  # fmt: skip


async def worked(world: World) -> None:
    """Two weeks of approved sheets and a period over them for each kind of pay rule."""

    def at(day: int, hour: int, minute: int = 0) -> datetime:
        return datetime(2026, 5, day, hour, minute, tzinfo=UTC)

    number = 0
    for day, more, lines in (
        (4, {}, [(SMITH, "9", {"started_at": at(4, 6), "ended_at": at(4, 15)}), (DIGGER, "8", {})]),
        (5, {"metadata": '{"overtime_approved": true}'}, [
            (SMITH, "4", {"started_at": at(5, 13), "ended_at": at(5, 17), "cost_code": "B2"}),
            (SMITH, "7.25", {"started_at": at(5, 5), "ended_at": at(5, 12, 15)}),
        ]),
        (6, {}, [(SMITH, "10", {"started_at": at(6, 19), "ended_at": at(7, 5, 30)})]),
        (7, {}, [(SMITH, "9", {}), (DIGGER, "8", {"employer_kind": "Subcontractor"})]),
        (8, {}, [(SMITH, "9", {}), (None, "3", {})]),
        (9, {}, [(SMITH, "5", {})]),
        (10, {}, [(DIGGER, "6.3333", {})]),
        (11, {"status": "submitted"}, [(SMITH, "8", {})]),
        (18, {}, [(SMITH, "8", {})]),
    ):  # fmt: skip
        sheet = ID.format(2000 + day)
        await world.fill(
            "oe_field_time_timesheet", id=sheet, project_id=SITE, reference=f"PAY-{day:02}", date=date(2026, 5, day),
            **{"status": "approved", **more},
        )  # fmt: skip
        for person, hours, extra in lines:
            number += 1
            await world.fill(
                "oe_field_time_line", id=ID.format(2100 + number), timesheet_id=sheet, resource_id=person,
                hours=Decimal(hours), **{"cost_code": "A1", **extra},
            )  # fmt: skip
    for key, country, profile in (
        (PLAIN, "", "neutral"),
        (GERMAN_PAY, "", "de_brtv_bau"),
        (AUSTRALIAN_PAY, "", "au_bcgoa"),
        (EMIRATI_PAY, "", "ae_labour_law"),
        (AMERICAN_PAY, "US", "retired"),
        (WITH_HOLIDAYS, "GB", "gb_cijc_cis"),
    ):
        more = {"country": country, "rule_profile": profile, "metadata": '{"kept": 1, "flags": {"old": true}}'}
        await period(world, key, SITE, date(2026, 5, 4), date(2026, 5, 17), **more)


async def leave(world: World) -> None:
    for name in [name for name in world.objects if name.startswith("w_")]:
        del world.objects[name]
    for table in ("oe_payroll_batch", "oe_payroll_period"):
        await world.db.execute(f"DELETE FROM {table} WHERE id::text LIKE $1", STEPS.format(0)[:-3] + "%")  # noqa: S608
    for project in (SITE, FRESH):
        await world.clear_apart(
            project, "oe_payroll_batch", "oe_payroll_period", "oe_field_time_timesheet", "oe_finance_ledger",
            "oe_costmodel_labour_worker_day", "oe_costmodel_budget_line",
        )  # fmt: skip
    foreign, tables = world.projects["foreign"], (
        "oe_fieldreports_report", "oe_field_diary_entry", "oe_field_time_timesheet",
    )  # fmt: skip
    for table in tables:
        await world.db.execute(f"DELETE FROM {table} WHERE project_id = $1", foreign)  # noqa: S608
    await world.clear_apart(APART, *tables, "oe_payroll_batch", "oe_payroll_period")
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
        and body["latest"]["flags"] == {"b": True, "a": 1}
        and body["latest_totals_by_type"] == {"regular": "7.50"}
    )


BATCHES, PERIODS = (API + "projects/{{{}}}/" + name for name in ("batches/", "periods/"))
PERIOD = f"{API}periods/"


def off(batch: str, payslip: str, line: int) -> str:
    return f"{BATCH}{batch}/entries/{payslip}/deductions/{ID.format(200 + line)}/"


def without(name: str, path: str, expect: int = 200, **how: Any) -> Case:
    if expect != 200:
        how = {"leaves": {}, **how}
    return Case(f"deduction {name}", path, method="DELETE", expect=expect, **{"who": "manager", **how})


def pay(net: str, taken: str, total: str) -> Any:
    """The net pay of the second payslip and the totals of its batch."""

    def check(body: Any) -> bool:
        return (body["entries"][1]["net_amount"], body["total_deductions"], body["total_net"]) == (net, taken, total)

    return check


def found(body: Any) -> bool:
    return [row["rule_id"].partition(".")[2] for row in body["findings"]] == [
        "hours_without_cost_code", "hours_without_cost_code", "overtime_without_approval",
        "employee_without_pay_rate", "exceeds_legal_maximum",
    ] and [week["payroll_number"] for week in body["certified_payroll_weeks"]] == ["1"]  # fmt: skip


EMPTY = [
    Case("no batches", BATCHES.format("shared"), who="manager", check=lambda body: body == []),
    Case(
        "no periods",
        PERIODS.format("shared"),
        who="manager",
        check=lambda body: body["items"] == [] and body["total"] == 0,
    ),
    Case("no batch", BATCH + FULL, who="manager", expect=404, by="python"),
    Case(
        "no period",
        f"{DASHBOARD}?project_id={{shared}}",
        who="manager",
        check=lambda body: body["latest"] is None,
    ),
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
        who="admin",
        check=lambda body: body["by_status"]["locked"] > 0 and body["latest"]["flags"] == {},
    ),
    # Nobody who may see the pay has the project "mine" but an administrator.
    Case("the newest of several periods", f"{DASHBOARD}?project_id={{mine}}", who="admin", check=newest),
    Case("the periods of a foreign project", f"{DASHBOARD}?project_id={{foreign}}", expect=404),
    Case("the periods of no project", DASHBOARD, who="admin", by="python"),
]
GERMAN = {"Accept-Language": "de"}
CASES += [
    Case("the batches of a project", BATCHES.format("shared"), check=lambda body: "entries" not in body[0]),
    Case("the second batch", BATCHES.format("shared") + "?offset=1&limit=1", check=lambda body: len(body) == 1),
    Case("the batches of a foreign project", BATCHES.format("foreign"), expect=404),
    Case(
        "the periods page",
        PERIODS.format("mine"),
        who="admin",
        check=lambda body: len(body["items"]) == body["total"] == 3,
    ),
    Case(
        "a later periods page",
        PERIODS.format("mine") + "?offset=1&limit=1",
        who="admin",
        check=lambda body: (len(body["items"]), body["total"], body["offset"], body["limit"]) == (1, 3, 1, 1),
    ),
    Case(
        "a page after the periods",
        PERIODS.format("mine") + "?offset=9",
        who="admin",
        check=lambda body: body["items"] == [],
    ),
    Case("the periods page of a foreign project", PERIODS.format("foreign"), expect=404),
    *[
        Case(f"{of} with {query}", path + query, expect=422, by="python")
        for of, path in (("batches", BATCHES.format("shared")), ("periods", PERIODS.format("mine")))
        for query in ("?limit=0", "?limit=501", "?offset=-1", "?limit=x")
    ],
    Case("a period with findings", PERIOD + WEEKLY, who="lead", check=found),
    Case("a period with findings, German", PERIOD + WEEKLY, who="lead", headers=GERMAN, check=found),
    Case(
        "a period without lines",
        PERIOD + ID.format(401),
        who="admin",
        check=lambda body: body["lines"] == body["findings"] == [],
    ),
    Case("a foreign period", PERIOD + ID.format(403), expect=404),
    Case("an unknown period", PERIOD + UNKNOWN, expect=404, by="python"),
    without("off", off(DRAFT, PAID, 60), check=pay("140.00", "90.00", "290.00")),
    without("that is no number", off(DRAFT, PAID, 62), check=pay("125.00", "105.00", "275.00")),
    without("of a payslip below zero", off(DRAFT, CLAMPED, 64), check=pay("124.99", "105.01", "274.99")),
    without("of an approved batch", off(APPROVED, ELSEWHERE, 70), 400),
    without("of an approved batch, German", off(APPROVED, ELSEWHERE, 70), 400, headers=GERMAN),
    without("of a payslip of another batch", off(DRAFT, ELSEWHERE, 70), 404),
    without("of another payslip", off(DRAFT, CLAMPED, 60), 404),
    without("of no payslip", off(DRAFT, UNKNOWN, 60), 404),
    without("that is not there", off(DRAFT, PAID, 99), 404),
    without("of no batch", off(UNKNOWN, PAID, 60), 404, by="python"),
    without("without the right", off(DRAFT, PAID, 60), 403, who="ann"),
    without("from outside the project", off(DRAFT, PAID, 60), 404, who="stranger"),
    without("of a foreign batch", off(FOREIGN_DRAFT, ID.format(181), 80), 404),
    without("taken off twice", off(DRAFT, PAID, 60), again=404),
]


def on(batch: str, payslip: str) -> str:
    return f"{BATCH}{batch}/entries/{payslip}/deductions/"


def add(name: str, path: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    if expect != 201:
        how = {"leaves": {}, **how}
    return Case(f"deduction {name}", path, method="POST", body=body, expect=expect, **{"who": "manager", **how})


LINE = {"label": " Pension ", "value": "10"}
FOUR = {"INSERT oe_payroll_deduction": 4, "UPDATE oe_payroll_entry": 1, "UPDATE oe_payroll_batch": 1}
CASES += [
    add("on, fixed", on(DRAFT, PAID), LINE),
    add("on, a percentage of the gross", on(DRAFT, PAID), LINE | {"mode": "percentage", "value": "2.5"}),
    add("on, a percentage of a base", on(DRAFT, PAID), LINE | {"mode": "percentage", "base_amount": "33.335"}),
    add("on, over a hundred per cent", on(DRAFT, PAID), LINE | {"mode": "percentage", "value": "150"}),
    add("on, more than the pay", on(DRAFT, PAID), LINE | {"value": "100000.005", "deduction_type": "tax"}),
    add("on with nothing but a label", on(DRAFT, PAID), {"label": "x"}),
    add("on an approved batch", on(APPROVED, ELSEWHERE), LINE, 400),
    add("on an approved batch, German", on(APPROVED, ELSEWHERE), LINE, 400, headers=GERMAN),
    add("on a payslip of another batch", on(DRAFT, ELSEWHERE), LINE, 404),
    add("on no batch", on(UNKNOWN, PAID), LINE, 404, by="python"),
    add("without a label", on(DRAFT, PAID), {}, 422, by="python"),
    add("of less than nothing", on(DRAFT, PAID), LINE | {"value": "-1"}, 422, by="python"),
    add("put on without the right", on(DRAFT, PAID), LINE, 403, who="ann"),
    add("put on from outside the project", on(DRAFT, PAID), LINE, 404, who="stranger"),
    add("put on twice", on(DRAFT, PAID), LINE, again=201),
    add("put on four times at once", on(DRAFT, PAID), LINE, alone=(201,) * 4, leaves=FOUR),
]
CASES += shipped.cases("/api/v1/payroll/rule-profiles/", who="manager")

# Without a project Python adds up all of them.
QUERY = {"GET " + DASHBOARD: "?project_id={shared}"}

def step(name: str, path: str, expect: int = 200, body: Any = None, **how: Any) -> Case:
    """A step others listen to: what they make of it counts as well."""
    how = {"who": "manager", "leaves": {} if expect >= 400 else None, **how}
    return Case(name, path, method="PATCH" if path.startswith(BATCH) else "POST", body=body, expect=expect, **how)


SUBMIT, FINALIZE, POST = (f"{BATCH}{{}}/{name}/" for name in ("submit", "finalize", "post"))
LOCK, REOPEN, COST = (f"{PERIOD}{{}}/{name}/" for name in ("lock", "reopen", "post-costs"))
WHY = {"reason": " Stunden fehlen "}


def is_now(state: str, **fields: Any) -> Any:
    return lambda body: body["status"] == state and all(body[name] == value for name, value in fields.items())


def paid_as(**hours: str) -> Any:
    """The hours of each pay type, and the period locked."""

    def check(body: Any) -> bool:
        found = {kind: sums["hours"] for kind, sums in body["totals_by_type"].items()}
        return body["status"] == "locked" and {kind: found.get(kind) for kind in hours} == hours

    return check


def events_of(body: Any) -> list[str]:
    return [event["action"] for event in body["events"]]


CASES += [
    step("batch sent for approval", SUBMIT.format(DRAFT), check=is_now("submitted"), again=200),
    step("batch sent already", SUBMIT.format(UNSPLIT), leaves={}, check=is_now("submitted")),
    step("batch sent after its approval", SUBMIT.format(PAYING), 400),
    step("batch approved over the hours of the site", FINALIZE.format(ON_SITE), check=is_now("approved"), again=200),
    step("batch approved without payslips", FINALIZE.format(UNSPLIT), check=is_now("approved")),
    step("batch approved already", FINALIZE.format(PAYING), leaves={}, check=is_now("approved")),
    step("batch over days another one pays", FINALIZE.format(TWICE), 409),
    step("batch over days another one pays, in the shared project", FINALIZE.format(DRAFT), 409),
    step("batch approved without a currency", FINALIZE.format(NO_CURRENCY), 400),
    step("batch approved in a project without a currency", FINALIZE.format(NOWHERE), 400, by="python"),
    step("batch approved in another state", FINALIZE.format(VOID), 400),
    step("batch approved twice at once", FINALIZE.format(UNSPLIT), together=2),
    step(
        "batch posted", POST.format(PAYING), again=200, check=is_now("posted", gl_transaction_ref=f"PAYROLL-{PAYING}")
    ),
    step("batch posted that is in the ledger", POST.format(ENTERED), check=is_now("posted")),
    step("batch posted already", POST.format(FULL), leaves={}, check=is_now("posted", gl_transaction_ref="GL-1")),
    step("batch posted without a currency", POST.format(NO_LEDGER), 400),
    step("batch posted before its approval", POST.format(DRAFT), 400),
    *[
        step(f"batch {name} {why}", path.format(key), code, who=who, by=by)
        for name, path in (("sent", SUBMIT), ("approved", FINALIZE), ("posted", POST))
        for why, key, who, code, by in (
            ("from outside the project", ON_SITE, "stranger", 404, "rust"),
            ("without the right", ON_SITE, "ann", 403, "rust"),
            ("that is not there", UNKNOWN, "manager", 404, "python"),
        )
    ],
    step(
        "period locked, plain hours",
        LOCK.format(PLAIN),
        again=200,
        check=lambda body: (
            paid_as(regular="67.5833")(body)
            and "P-7" in {line["employee_number"] for line in body["lines"]}
            and events_of(body) == ["locked"]
        ),
    ),
    step(
        "period locked with night work and overtime",
        LOCK.format(GERMAN_PAY),
        check=lambda body: (
            paid_as(night_premium="9.00", sunday="6.3333")(body)
            and "exceeds_legal_maximum" in {row["rule_id"].partition(".")[2] for row in body["findings"]}
        ),
    ),
    step("period locked with allowances", LOCK.format(AUSTRALIAN_PAY), check=paid_as(saturday="5.0000", per_diem="0")),
    step("period locked with short nights", LOCK.format(EMIRATI_PAY), check=paid_as(night_premium="6.00")),
    step(
        "period locked by the rules of its country",
        LOCK.format(AMERICAN_PAY),
        check=lambda body: body["flags"] == {"prevailing_wage": True} and paid_as(overtime_weekly="13.2500")(body),
    ),
    step("period locked with public holidays", LOCK.format(WITH_HOLIDAYS), by="python"),
    step("period locked already", LOCK.format(CLOSED), leaves={}, check=is_now("exported")),
    step(
        "period opened again",
        REOPEN.format(CLOSED),
        body=WHY,
        again=200,
        check=lambda body: body["locked_at"] is None and body["events"][-1]["reason"] == "Stunden fehlen",
    ),
    step("period opened that is open", REOPEN.format(PLAIN), body=WHY, leaves={}, check=is_now("open")),
    step("period opened for blanks", REOPEN.format(CLOSED), 422, {"reason": "    "}),
    *[
        step(f"period opened with {name}", REOPEN.format(CLOSED), 422, body, by="python")
        for name, body in (("a short reason", {"reason": "ab"}), ("no reason", {}), ("a null", {"reason": None}))
    ],
    step(
        "period put on the budget",
        COST.format(CLOSED),
        again=200,
        check=is_now("exported", posted_ref=f"PAYROLL-PERIOD-{CLOSED}"),
    ),
    step("period put on the budget while open", COST.format(PLAIN), 409),
    step("period put on the budget without a currency", COST.format(UNPRICED), 400),
    step("period put on the budget of a project without a currency", COST.format(NO_BASE), 400, by="python"),
    *[
        step(f"period {name} {why}", path.format(key), code, WHY if path == REOPEN else None, who=who, by=by)
        for name, path in (("locked", LOCK), ("opened", REOPEN), ("put on the budget", COST))
        for why, key, who, code, by in (
            ("from outside the project", CLOSED, "stranger", 404, "rust"),
            ("without the right", CLOSED, "ann", 403, "rust"),
            ("that is not there", UNKNOWN, "manager", 404, "python"),
        )
    ],
]
_BATCH_ROUTE, _PERIOD_ROUTE = f"{BATCH}{{batch_id}}", f"{PERIOD}{{period_id}}"
RECORDS = {
    f"PATCH {_BATCH_ROUTE}/submit/": "w_draft",
    f"PATCH {_BATCH_ROUTE}/finalize/": "w_submitted",
    f"PATCH {_BATCH_ROUTE}/post/": "w_approved",
    f"POST {_PERIOD_ROUTE}/lock/": "w_open",
    f"POST {_PERIOD_ROUTE}/reopen/": "w_locked",
    f"POST {_PERIOD_ROUTE}/post-costs/": "w_locked",
}
BODY = {f"POST {_PERIOD_ROUTE}/reopen/": {"reason": "Nachtrag"}}
#: Python saves the cost and the step one after the other.
IN_STEPS = set(RECORDS)

# The record of the first case is in a project only the lead may open.
READERS = dict.fromkeys(
    ("GET /api/v1/payroll/periods/{period_id}",),
    Reader(("lead",), refused=404, by="rust"),
)
