"""BI dashboards: reports, schedules, filters and alert rules, as each caller may see and change them."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import shipped
from kit import (
    UNKNOWN,
    Case,
    Reader,
    World,
    as_sent,
)

TABLES = [
    "oe_bi_dashboards_alert_rule",
    "oe_bi_dashboards_kpi_value",
    "oe_bi_dashboards_benchmark_set",
    "oe_bi_dashboards_kpi_definition",
    "oe_bi_dashboards_widget",
    "oe_bi_dashboards_dashboard",
    "oe_bi_dashboards_report_schedule",
    "oe_bi_dashboards_report_definition",
    "oe_bi_dashboards_saved_filter",
]
ROOT = "/api/v1/bi-dashboards/"
REPORTS, SCHEDULES, FILTERS = ROOT + "reports", ROOT + "report-schedules", ROOT + "saved-filters"
KPIS, DASHBOARDS = ROOT + "kpis", ROOT + "dashboards"
START = datetime(2026, 4, 2, 9, 0, 0, 120000, tzinfo=UTC)
ID = "b1d00000-0000-4000-8000-{:012d}"
ALERTS, HISTORY = ROOT + "alerts", KPIS + "/b.own/history"
SETS, OPTIONS = ROOT + "performance/benchmark-sets", ROOT + "performance/cohort-options"
BILL = ID.format(900)
PRESET = "labour_hours_per_installed_unit"
TRAITS = "SELECT region, client_id, project_type FROM oe_projects_project WHERE id = $1"
#: What the projects said before `arrive`.
KEPT: dict[str, tuple] = {}


async def seed(world: World) -> None:
    ann, ben, shared = world.people["ann"], world.people["ben"], world.projects["shared"]
    record = json.dumps({"b": 1, "a": {"z": None, "share": 0.5}})
    for number, code, owner, scope, project in (
        (1, "c-own", ann, "personal", None),
        (2, "a-global", ben, "global", shared),
        (3, "b-role", None, "role", world.projects["own"]),
        (4, "d-bens", ben, "personal", None),
        (5, "e-managers", world.people["manager"], "personal", None),
    ):
        await world.add(
            "oe_bi_dashboards_report_definition",
            id=ID.format(number),
            code=code,
            name=f"Bericht «{code}»",
            description="",
            owner_user_id=owner,
            source_modules=json.dumps(["boq"]),
            query_spec_json=json.dumps({"kpis": ["d.named"]}) if number == 4 else record,
            output_format="pdf",
            template_ref=None if number % 2 else "t",
            scope=scope,
            project_id=project,
        )
    # Each schedule has its own next run and only one has none.
    for number, report, project, days in (
        (1, 1, None, 3),
        (2, 2, shared, 1),
        (3, 2, None, None),
        (4, 4, None, 2),
        (5, 5, None, 4),
    ):
        await world.add(
            "oe_bi_dashboards_report_schedule",
            id=ID.format(100 + number),
            report_definition_id=ID.format(report),
            frequency="weekly",
            day_of_week=None if days is None else days,
            time_of_day="08:00",
            timezone="Europe/Berlin",
            recipients_json=json.dumps([{"type": "email", "value": "a@example.com"}]),
            enabled=number != 3,
            next_run_at=None if days is None else START + timedelta(days=days),
            filter_overrides_json=record,
            project_id=project,
        )
    for number, name, owner, scope, module, readers, project in (
        (1, "c mine", ann, "personal", "boq", [], None),
        (2, "a global", ben, "global", "risk", [], shared),
        (3, "b shared with ann", ben, "personal", "boq", [ann], None),
        (4, "d bens", ben, "personal", "boq", [], None),
        (5, "0 shared, sorted after the own ones", None, "personal", "boq", [ann], None),
    ):
        await world.add(
            "oe_bi_dashboards_saved_filter",
            id=ID.format(200 + number),
            name=name,
            owner_user_id=owner,
            scope=scope,
            module=module,
            filter_json=record,
            is_default=number == 1,
            shared_with_user_ids_json=json.dumps(readers),
            project_id=project,
        )
    await add_definitions(world)
    await add_figures(world)
    await for_writes(world)


async def add_definitions(world: World) -> None:
    ann, ben, shared = world.people["ann"], world.people["ben"], world.projects["shared"]
    record = json.dumps({"b": 1, "a": {"z": None, "share": 0.5}})
    for number, code, category, target, project in (
        (1, "b.own", "cost", Decimal("1.5"), shared),
        (2, "a.all", "safety", None, None),
        (3, "c.other", "cost", Decimal(0), world.projects["own"]),
        (4, "d.named", "quality", None, shared),
        (5, "e.spare", "site_control", None, None),
    ):
        await world.add(
            "oe_bi_dashboards_kpi_definition",
            id=ID.format(300 + number),
            code=code,
            name=f"KPI «{code}»",
            description="",
            formula_ref="spec",
            source_modules=json.dumps(["boq"]),
            unit="ratio",
            target_default=target,
            aggregation="last",
            category=category,
            is_system=number == 2,
            scope="project",
            spec_json=record,
            project_id=project,
        )
    for number, name, owner, scope, project in (
        (1, "mine", ann, "personal", None),
        (2, "for all", ben, "global", shared),
        (3, "for a role", None, "role", world.projects["own"]),
        (4, "bens", ben, "personal", None),
        (5, "the manager's", world.people["manager"], "personal", None),
        (6, "of a team", ben, "project", shared),
        (7, "of another team", ben, "project", world.projects["foreign"]),
    ):
        await world.add(
            "oe_bi_dashboards_dashboard",
            id=ID.format(400 + number),
            name=name,
            description="",
            owner_user_id=owner,
            scope=scope,
            role_ref="manager" if scope == "role" else None,
            project_id=project,
            layout_json=record,
            is_default=number == 1,
            refresh_interval_seconds=300,
            cross_filter_enabled=False,
        )


async def add_figures(world: World) -> None:
    """Alert rules, stored values and benchmark sets, each with rows the caller must not see."""
    ann, ben = world.people["ann"], world.people["ben"]
    tree = json.dumps({"op": "and", "args": [{"op": "lt", "left": {"op": "kpi", "code": "d.named"}}]})
    for number, name, project in (
        (1, "c of the team", "shared"),
        (2, "a for all", None),
        (3, "b of somebody else", "foreign"),
        (4, "d of the team", "shared"),
    ):
        await world.add(
            "oe_bi_dashboards_alert_rule",
            id=ID.format(500 + number),
            name=name,
            kpi_code="b.own",
            condition="below",
            threshold_value=Decimal("0.95") if number % 2 else Decimal(0),
            threshold_unit=None if number % 2 else "ratio",
            severity="warning",
            scope_project_id=None if project is None else world.projects[project],
            recipients_json=json.dumps([{"type": "role", "value": "manager"}]),
            channels_json=json.dumps(["email"]),
            throttle_seconds=3600,
            last_triggered_at=START if number == 1 else None,
            enabled=number != 4,
            expression_json=tree if number == 3 else "{}",
        )
    for number, (project, month, boq) in enumerate(
        (
            ("shared", 1, None),
            ("shared", 3, None),
            ("shared", 2, None),
            ("shared", 4, BILL),
            ("foreign", 5, None),
            ("mine", 6, None),
            (None, 7, None),
        )
    ):
        await world.add(
            "oe_bi_dashboards_kpi_value",
            kpi_code="b.own",
            project_id=None if project is None else world.projects[project],
            boq_id=boq,
            period_start=date(2026, month, 1),
            period_end=date(2026, month, 28),
            value=Decimal(number) / 3,
            unit="ratio",
            computed_at=START + timedelta(days=number),
            source_record_count=number,
        )
    cohort = {
        "project_ids": [ID.format(1), ID.format(2), ID.format(1)],
        "regions": [" DE ", "", "DE", "Québec"],
        "row_filters": [{"field": "x", "value": [1, None]}],
        "period_start": "2026-01-01",
    }
    for number, name, owner, scope, chosen in (
        (1, "c mine", ann, "personal", cohort),
        (2, "a shared", ben, "shared", {}),
        (3, "b bens own", ben, "personal", {}),
        (4, "d of nobody", None, "shared", {"clients": ["K-1"], "period_end": None}),
        (5, "e mine, shared", ann, "shared", {"clients": ["K-1"]}),
    ):
        await world.add(
            "oe_bi_dashboards_benchmark_set",
            id=ID.format(600 + number),
            name=name,
            description="",
            owner_user_id=owner,
            scope=scope,
            kpis_json=json.dumps([PRESET] if number == 5 else ["b.own"]),
            cohort_json=json.dumps(chosen),
            statistic="weighted",
            min_projects=3,
            min_records=0,
            convert_units=True,
            split_by="region" if number == 1 else None,
            reporting_currency="EUR" if number == 1 else None,
        )


async def arrive(world: World) -> None:
    await world.fill("oe_boq_boq", id=BILL, project_id=world.projects["shared"], name="valued", status="draft")
    for project, region, client, kind in (
        ("shared", " Österreich ", "K-2", "residential"),
        ("mine", "DACH", "K-1", None),
        ("foreign", "nur Fremde", "K-9", "road"),
    ):
        row = await world.db.fetchrow(TRAITS, world.projects[project])
        KEPT[world.projects[project]] = tuple(row)
        await world.db.execute(
            "UPDATE oe_projects_project SET region = $1, client_id = $2, project_type = $3 WHERE id = $4",
            region,
            client,
            kind,
            world.projects[project],
        )


async def leave(world: World) -> None:
    for project, kept in KEPT.items():
        await world.db.execute(
            "UPDATE oe_projects_project SET region = $1, client_id = $2, project_type = $3 WHERE id = $4",
            *kept,
            project,
        )
    KEPT.clear()
    await world.db.execute("DELETE FROM oe_boq_boq WHERE id = $1", BILL)


async def for_writes(world: World) -> None:
    """A widget of the caller and one of another person."""
    for number, dashboard in ((1, 1), (2, 4)):
        await world.add(
            "oe_bi_dashboards_widget",
            id=ID.format(500 + number),
            dashboard_id=ID.format(400 + dashboard),
            widget_type="kpi_card",
            kpi_code="a.all",
            order_seq=number,
        )


def write(method: str, name: str, path: str, body=None, expect: int = 200, leaves=None, **how) -> Case:
    """One write. A refusal leaves nothing behind, whoever gives it."""
    if leaves is None and expect >= 400:
        leaves = {}
    return Case(name, path, method=method, body=body, expect=expect, leaves=leaves, **how)


WIDGETS = ROOT + "widgets/"
DASHBOARD = "oe_bi_dashboards_dashboard"
MINE, BENS = ID.format(401), ID.format(404)
READERS = {
    "PATCH /api/v1/bi-dashboards/performance/benchmark-sets/{set_id}": Reader(
        ("ann",), refused=404, admin=False, by="rust"
    ),
    "POST /api/v1/bi-dashboards/report-schedules": Reader(("manager",), refused=404, by="rust"),
    "PATCH /api/v1/bi-dashboards/report-schedules/{schedule_id}": Reader(("manager",), refused=404, by="rust"),
    "POST /api/v1/bi-dashboards/widgets": Reader(("ann",), refused=404, by="rust"),
    "PATCH /api/v1/bi-dashboards/widgets/{widget_id}": Reader(("ann",), refused=404, by="rust"),
    "/api/v1/bi-dashboards/performance/benchmark-sets/{set_id}": Reader(("ann",), refused=404, admin=False),
    # Only the owner may share a filter, an administrator no more than others.
    "POST /api/v1/bi-dashboards/saved-filters/{filter_id}/share": Reader(
        ("ann",), refused=404, admin=False, by="rust"
    ),
    "DELETE /api/v1/bi-dashboards/dashboards/{dashboard_id}": Reader(("ann",), refused=404, by="rust"),
    "DELETE /api/v1/bi-dashboards/performance/benchmark-sets/{set_id}": Reader(
        ("ann",), refused=404, admin=False, by="rust"
    ),
}


def dashboard_writes() -> list[Case]:
    made, changed = {f"INSERT {DASHBOARD}": 1}, {f"UPDATE {DASHBOARD}": 1}
    every = {
        "name": "D \u00e4",
        "description": " d ",
        "scope": "role",
        "role_ref": "manager",
        "project_id": "{shared}",
        "layout_json": {"b": 1, "a": [None, True, "x"]},
        "is_default": True,
        "refresh_interval_seconds": 10,
        "cross_filter_enabled": True,
    }
    one, bens = DASHBOARDS + "/" + MINE, DASHBOARDS + "/" + BENS
    none = DASHBOARDS + "/" + UNKNOWN
    new = {"name": "n"}
    moved = {"name": "x", "project_id": "{shared}", "layout_json": {}}
    widget = {"DELETE oe_bi_dashboards_widget": 1}
    return [
        write("POST", "create dashboard: the least", DASHBOARDS, new, 201, made),
        write("POST", "create dashboard: every field", DASHBOARDS, every, 201, made),
        write("POST", "create dashboard: no name", DASHBOARDS, {}, 422, by="python"),
        write("POST", "create dashboard: a viewer", DASHBOARDS, new, 403, by="python", who="viewer"),
        write("POST", "create dashboard: a person outside", DASHBOARDS, every, 404, who="stranger"),
        write("PATCH", "update dashboard", one, moved, 200, changed),
        write("PATCH", "update dashboard: nothing new", one, {"name": "mine", "scope": None}, 200, {}),
        write("PATCH", "update dashboard: of another", bens, {"name": "x"}, 404),
        write("PATCH", "update dashboard: an admin", bens, {"name": "x"}, 200, changed, who="admin"),
        write("PATCH", "update dashboard: a foreign project", one, {"project_id": "{foreign}"}, 404),
        write("PATCH", "update dashboard: unknown", none, {"name": "x"}, 404),
        write("DELETE", "delete dashboard", one, expect=204),
        write("DELETE", "delete dashboard: again", one, expect=204, again=404),
        write("DELETE", "delete dashboard: of another", bens, expect=404),
        write("DELETE", "delete dashboard: unknown", none, expect=404),
        write("DELETE", "delete dashboard: a viewer", one, expect=403, by="python", who="viewer"),
        write("DELETE", "delete widget", WIDGETS + ID.format(501), expect=204, leaves=widget),
        write("DELETE", "delete widget: of another", WIDGETS + ID.format(502), expect=404),
        write("DELETE", "delete widget: unknown", WIDGETS + UNKNOWN, expect=404),
    ]


def report_and_filter_writes() -> list[Case]:
    report = {"code": "N-1", "name": "n"}
    full = {
        **report,
        "description": "d",
        "source_modules": ["boq", "risk"],
        "query_spec_json": {"z": 1, "a": {}},
        "output_format": "xlsx",
        "template_ref": "t",
        "scope": "global",
        "project_id": "{shared}",
    }
    view = {"name": "f", "module": "boq"}
    wide = {
        **view,
        "filter_json": {"a": 1},
        "is_default": True,
        "shared_with_user_ids": [BENS],
        "project_id": "{shared}",
    }
    reports = {"INSERT oe_bi_dashboards_report_definition": 1}
    filters = {"INSERT oe_bi_dashboards_saved_filter": 1}
    taken = {**report, "code": "c-own"}
    return [
        write("POST", "create report: the least", REPORTS, report, 201, reports),
        write("POST", "create report: every field", REPORTS, full, 201, reports),
        write("POST", "create report: a taken code", REPORTS, taken, 409),
        write("POST", "create report: twice", REPORTS, report, 201, reports, again=409),
        write("POST", "create report: a person outside", REPORTS, full, 404, who="stranger"),
        write("POST", "create report: a viewer", REPORTS, report, 403, by="python", who="viewer"),
        write("POST", "create filter: the least", FILTERS, view, 201, filters),
        write("POST", "create filter: every field", FILTERS, wide, 201, filters),
        write("POST", "create filter: no module", FILTERS, {"name": "f"}, 422, by="python"),
        write("POST", "create filter: a person outside", FILTERS, wide, 404, who="stranger"),
        write("POST", "create filter: a viewer", FILTERS, view, 403, by="python", who="viewer"),
    ]


def alert_and_set_writes() -> list[Case]:
    who = {"who": "manager"}
    rule = {"name": "r", "kpi_code": "a.all"}
    full = {
        **rule,
        "condition": "above",
        "threshold_value": "1234.5",
        "threshold_unit": "%",
        "severity": "critical",
        "scope_project_id": "{shared}",
        "recipients_json": [{"type": "email", "value": "a@example.com"}],
        "channels_json": ["email"],
        "throttle_seconds": 0,
        "enabled": False,
    }
    made = {"INSERT oe_bi_dashboards_alert_rule": 1}
    changed = {"UPDATE oe_bi_dashboards_alert_rule": 1}
    own, off = f"{ALERTS}/{ID.format(502)}/toggle", "/toggle?enabled=false"
    one, shared = own + "?enabled=false", f"{ALERTS}/{ID.format(501)}{off}"
    far = f"{ALERTS}/{ID.format(503)}{off}"
    mine, bens = f"{SETS}/{ID.format(601)}", f"{SETS}/{ID.format(602)}"
    odd = {**rule, "condition": "x"}
    gone = {"DELETE oe_bi_dashboards_benchmark_set": 1}
    return [
        write("POST", "create alert: the least", ALERTS, rule, 201, made, **who),
        write("POST", "create alert: every field", ALERTS, full, 201, made, **who),
        write("POST", "create alert: an unknown condition", ALERTS, odd, 201, made, **who),
        write("POST", "create alert: a person outside", ALERTS, full, 404, who="stranger"),
        write("POST", "create alert: an editor", ALERTS, rule, 403, by="python"),
        write("PATCH", "toggle off", one, expect=200, leaves=changed, **who),
        write("PATCH", "toggle as it is", own + "?enabled=1", expect=200, leaves={}, **who),
        write("PATCH", "toggle: no value", own, expect=422, by="python", **who),
        write("PATCH", "toggle: unknown", f"{ALERTS}/{UNKNOWN}{off}", expect=404, **who),
        write("PATCH", "toggle: a person outside", shared, expect=404, who="stranger"),
        write("PATCH", "toggle: a foreign project", far, expect=404, **who),
        write("PATCH", "toggle: an editor", one, expect=403, by="python"),
        write("DELETE", "delete set", mine, expect=204, leaves=gone),
        write("DELETE", "delete set: of another", bens, expect=404),
        write("DELETE", "delete set: unknown", f"{SETS}/{UNKNOWN}", expect=404),
        write("DELETE", "delete set: a viewer", mine, expect=403, by="python", who="viewer"),
    ]


KPI = "oe_bi_dashboards_kpi_definition"
SPEC = {"entity": "boq_position", "aggregation": "sum", "field": "amount"}


def definition_writes() -> list[Case]:
    who = {"who": "manager"}
    least = {"code": "x_least", "name": "L", "spec": SPEC}
    filters = [
        {"value": ["m2", "m3"], "op": "in", "field": "unit"},
        {"field": "amount", "op": "gte", "value": "10.50"},
        {"field": "parent_id", "op": "is_null"},
        {"field": "classification.din276", "op": "eq", "value": "330"},
    ]
    full = {
        "code": "x_full",
        "name": "F \u00e4",
        "description": " d ",
        "unit": "currency",
        "target_default": "12.5",
        "aggregation": "sum",
        "category": "financial",
        "project_id": "{shared}",
        "scope": "estimate",
        "spec": {"filters": filters, "group_by": "boq_id", **SPEC},
    }

    def sent(**changed) -> dict:
        return {**least, "code": "x_other", **changed}

    def spec(**changed) -> dict:
        return sent(spec={**SPEC, **changed})

    count = sent(spec={"entity": "boq_position", "aggregation": "count", "filters": None})
    ratio = spec(aggregation=" ratio ", denominator_field="quantity")
    weighted = spec(aggregation="weighted_avg", field="confidence", weight_field="amount")
    labelled = spec(group_by="unit", label_field="description", filters=[])
    project = sent(scope="estimate", spec={"entity": "project", "aggregation": "count"})
    far = {**least, "project_id": "{shared}"}
    made = [
        ("the least", least),
        ("every field", full),
        ("a count", count),
        ("a ratio", ratio),
        ("a weighted mean", weighted),
        ("a label of its own", labelled),
    ]
    refused = [
        ("a code of the platform", sent(code="cpi"), 409),
        ("a code in capitals", sent(code="X"), 422),
        ("an unknown entity", spec(entity="nothing"), 422),
        ("an unknown field", spec(field="nothing"), 422),
        ("a sum of a text", spec(field="unit"), 422),
        ("a filter of no kind", spec(filters=[{"field": "unit", "op": "like", "value": "m"}]), 422),
        ("an estimate of a project", project, 422),
        ("no spec", {"code": "x_other", "name": "L"}, 422),
    ]
    one = KPIS + "/"
    return [
        *[write("POST", f"create kpi: {name}", KPIS, body, 201, **who) for name, body in made],
        write("POST", "create kpi: twice", KPIS, least, 201, again=409, **who),
        *[write("POST", f"create kpi: {name}", KPIS, body, code, by="python", **who) for name, body, code in refused],
        write("POST", "create kpi: a person outside", KPIS, far, 404, who="stranger"),
        write("POST", "create kpi: an editor", KPIS, least, 403, by="python"),
        write("DELETE", "delete kpi", one + "e.spare", expect=204, **who),
        write("DELETE", "delete kpi: again", one + "e.spare", expect=204, again=404, **who),
        write("DELETE", "delete kpi: of any project", one + "c.other", expect=204, who="admin"),
        write("DELETE", "delete kpi: in use by alerts", one + "b.own", expect=409, **who),
        write("DELETE", "delete kpi: named in a rule and a report", one + "d.named", expect=409, **who),
        write("DELETE", "delete kpi: of the platform", one + "a.all", expect=409, **who),
        write("DELETE", "delete kpi: of a foreign project", one + "c.other", expect=404, **who),
        write("DELETE", "delete kpi: unknown", one + "nothing", expect=404, **who),
        write("DELETE", "delete kpi: an editor", one + "e.spare", expect=403, by="python"),
    ]


TEMPLATES = ROOT + "dashboard-templates/"


def sharing_and_templates() -> list[Case]:
    def share(number: int) -> str:
        return f"{FILTERS}/{ID.format(200 + number)}/share"

    def install(code: str, project: str = "{shared}") -> str:
        return f"{TEMPLATES}{code}/install?project_id={project}"

    to = {"user_ids": ["{ben}", BENS, "{ben}"]}
    return [
        write("POST", "share filter", share(1), to),
        write("POST", "share filter: again", share(1), to, again=200),
        write("POST", "share filter: of another", share(3), to, 404),
        write("POST", "share filter: an admin", share(1), to, 404, who="admin"),
        write("POST", "share filter: of nobody", share(5), to, 404),
        write("POST", "share filter: unknown", share(99), to, 404),
        write("POST", "share filter: with nobody", share(1), {"user_ids": []}, 422, by="python"),
        write("POST", "share filter: a viewer", share(1), to, 403, by="python", who="viewer"),
        write("POST", "install template", install("site_control"), expect=201),
        write("POST", "install template: again", install("site_control"), expect=201, again=200),
        write("POST", "install template: of documents", install("cde_health"), expect=201),
        write("POST", "install template: unknown", install("nothing"), expect=404),
        write("POST", "install template: a foreign project", install("site_control", "{foreign}"), expect=404),
        write("POST", "install template: no project", TEMPLATES + "site_control/install", expect=422, by="python"),
        write("POST", "install template: a viewer", install("site_control"), expect=403, by="python", who="viewer"),
    ]


BODY = {
    "POST " + DASHBOARDS: {"name": "B"},
    "PATCH " + DASHBOARDS + "/{dashboard_id}": {"name": "B"},
    "POST " + REPORTS: {"code": "B-1", "name": "B"},
    "POST " + FILTERS: {"name": "B", "module": "boq"},
    "POST " + ALERTS: {"name": "B", "kpi_code": "a.all"},
    "POST " + SCHEDULES: {"report_definition_id": ID.format(5)},
    "PATCH " + SCHEDULES + "/{schedule_id}": {"timezone": "Asia/Tokyo"},
    "POST " + DASHBOARDS + "/{dashboard_id}/snapshot-schedule": {"project_id": "{shared}"},
    "POST " + ROOT + "widgets": {"dashboard_id": ID.format(401), "kpi_code": "cpi"},
    "PATCH " + ROOT + "widgets/{widget_id}": {"order_seq": 9},
    "POST " + SETS: {"name": "B", "kpis": [PRESET]},
    "PATCH " + SETS + "/{set_id}": {"name": "B"},
    "POST " + KPIS: {"code": "x_body", "name": "B", "spec": SPEC},
    "POST " + FILTERS + "/{filter_id}/share": {"user_ids": [BENS]},
}
QUERY = {
    "PATCH " + ALERTS + "/{alert_id}/toggle": "?enabled=true",
    "POST " + TEMPLATES + "{code}/install": "?project_id={shared}",
}


def named(key: str, *wanted: str):  # noqa: ANN201
    return lambda body: [item[key] for item in body] == list(wanted)


def schedules(*numbers: int):  # noqa: ANN201
    return lambda body: [item["id"] for item in body] == [ID.format(100 + n) for n in numbers]


def shared_cases(what: str, path: str) -> list[Case]:
    return [
        Case(f"{what}, German", path, headers={"Accept-Language": "de"}),
        Case(f"{what} of a project", path + "?project_id={shared}"),
        Case(f"{what} of a foreign project", path + "?project_id={foreign}", who="stranger", expect=404),
        Case(f"{what} of a project that is none", path + "?project_id=nothing", expect=422, by="python"),
    ]


def months(*wanted: int):  # noqa: ANN201
    return lambda body: [int(point["period_start"][5:7]) for point in body["history"]] == list(wanted)


FIGURES = [
    Case("alerts of the caller's projects", ALERTS, check=named("name", "a for all", "c of the team", "d of the team")),
    Case("every alert", ALERTS, who="admin", check=lambda body: len(body) == 4),
    Case("alerts of no project only", ALERTS, who="stranger", check=named("name", "a for all")),
    Case("values of a project, oldest first", HISTORY + "?project_id={shared}", check=months(1, 2, 3)),
    Case("the newest value", HISTORY + "?project_id={shared}&limit=1", check=months(3)),
    Case("values of one estimate", HISTORY + "?boq_id=" + BILL, check=months(4)),
    Case("values of the caller's projects", HISTORY, check=months(1, 2, 3, 6)),
    Case("values of every project", HISTORY, who="admin", check=lambda body: len(body["history"]) == 6),
    Case("values of nobody's projects", HISTORY, who="stranger", check=months()),
    Case("values of a foreign project", HISTORY + "?project_id={foreign}", expect=404),
    Case("values of a foreign estimate", HISTORY + "?boq_id=" + BILL, who="stranger", expect=404),
    Case("values of an unknown estimate", HISTORY + "?boq_id=" + ID.format(901), expect=404, by="python"),
    Case("an estimate of another project", HISTORY + "?project_id={mine}&boq_id=" + BILL, expect=400, by="python"),
    Case("too many values", HISTORY + "?limit=501", expect=422, by="python"),
    Case("values of an unknown indicator", KPIS + "/nothing/history", check=months()),
    Case(
        "own and shared sets",
        SETS,
        check=lambda body: [row["name"][0] for row in body["items"]] == ["a", "c", "d", "e"],
    ),
    Case("sets of somebody else", SETS, who="stranger", check=lambda body: body["total"] == 3),
    Case("a page of sets", SETS + "?offset=1&limit=1", check=lambda body: len(body["items"]) == 1),
    Case("no page of sets", SETS + "?limit=0", expect=422, by="python"),
    Case(
        "an own set, cleaned",
        f"{SETS}/{ID.format(601)}",
        check=lambda body: body["cohort"]["regions"] == ["DE", "Québec"],
    ),
    Case("a shared set", f"{SETS}/{ID.format(602)}", check=lambda body: not body["is_owner"]),
    Case("a set of somebody else", f"{SETS}/{ID.format(603)}", expect=404, by="python"),
    Case("a set that is none", f"{SETS}/{ID.format(699)}", expect=404, by="python"),
    Case("options of the caller", OPTIONS, check=lambda body: body["regions"] == ["DACH", "Österreich"]),
    Case("options of an administrator", OPTIONS, who="admin", check=lambda body: "nur Fremde" in body["regions"]),
    Case("options of somebody without projects", OPTIONS, who="stranger", check=lambda body: body["clients"] == []),
]

EMPTY = [
    Case("no value", HISTORY, check=months()),
    Case("no set", SETS, check=lambda body: body["total"] == 0),
    Case("no alert", ALERTS, check=lambda body: body == []),
    *[
        Case(f"nothing under {path}", path, check=lambda body: body == [])
        for path in (KPIS, DASHBOARDS, REPORTS, SCHEDULES, FILTERS)
    ],
]
CASES = [
    *FIGURES,
    Case("every definition by code", KPIS, check=named("code", "a.all", "b.own", "c.other", "d.named", "e.spare")),
    *shared_cases("definitions", KPIS),
    Case("definitions of one category", KPIS + "?category=cost", check=named("code", "b.own", "c.other")),
    Case("definitions of an unknown category", KPIS + "?category=nothing", check=lambda body: body == []),
    Case("own and common dashboards", DASHBOARDS, check=named("name", "for all", "mine", "for a role")),
    *shared_cases("dashboards", DASHBOARDS),
    Case("own and common reports by code", REPORTS, check=named("code", "a-global", "b-role", "c-own")),
    *shared_cases("reports", REPORTS),
    Case("reports of one project", REPORTS + "?project_id={shared}", check=named("code", "a-global", "c-own")),
    Case("schedules by next run", SCHEDULES, check=schedules(2, 1, 3)),
    *shared_cases("schedules", SCHEDULES),
    Case(
        "own and common filters before the shared ones",
        FILTERS,
        check=named("name", "a global", "c mine", "0 shared, sorted after the own ones", "b shared with ann"),
    ),
    *shared_cases("filters", FILTERS),
    Case(
        "filters of one module",
        FILTERS + "?module=boq",
        check=named("name", "c mine", "0 shared, sorted after the own ones", "b shared with ann"),
    ),
    Case("filters of an unknown module", FILTERS + "?module=nothing", check=lambda body: body == []),
    *dashboard_writes(),
    *report_and_filter_writes(),
    *alert_and_set_writes(),
    *definition_writes(),
    *sharing_and_templates(),
]
CASES += shipped.cases(
    "/api/v1/bi-dashboards/dashboard-templates",
    "/api/v1/bi-dashboards/widget-types",
    "/api/v1/bi-dashboards/kpis/spec-catalog",
    "/api/v1/bi-dashboards/performance/presets",
)


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "create dashboard: the least", "layout"),
    as_sent(CASES, "create alert: the least", "expression"),
    as_sent(CASES, "create filter: the least", "filter"),
]

# ── Schedules, widgets and benchmark sets ────────────────────────────────────

PLAN, REPORT = "oe_bi_dashboards_report_schedule", "oe_bi_dashboards_report_definition"
BOX, MARK = "oe_bi_dashboards_widget", "oe_bi_dashboards_benchmark_set"
GERMAN = {"Accept-Language": "de"}


def schedule_writes() -> list[Case]:
    made, changed = {f"INSERT {PLAN}": 1}, {f"UPDATE {PLAN}": 1}
    least = {"report_definition_id": ID.format(5)}
    every = {
        **least,
        "frequency": "monthly",
        "day_of_week": 6,
        "day_of_month": 31,
        "time_of_day": "23:59",
        "timezone": "Europe/Berlin",
        "recipients_json": [{"type": "email", "value": "a@example.com"}, {}],
        "enabled": False,
        "filter_overrides_json": {"z": 1, "a": [None, {"y": 1, "b": 2}]},
        "project_id": "{shared}",
    }
    one, shared, bens = (f"{SCHEDULES}/{ID.format(number)}" for number in (105, 102, 104))

    def post(name: str, body: dict, expect: int = 201, **how) -> Case:
        how.setdefault("who", "manager")
        return write(
            "POST", f"schedule a report: {name}", SCHEDULES, body, expect, made if expect < 400 else None, **how
        )

    def patch(name: str, body: dict, expect: int = 200, path: str = one, leaves=changed, **how) -> Case:
        how.setdefault("who", "manager")
        return write("PATCH", f"change a schedule: {name}", path, body, expect, leaves if expect < 400 else None, **how)

    return [
        post("the least", least),
        post("every field", every),
        post("weekly", {**least, "frequency": "weekly", "day_of_week": 3, "time_of_day": "00:00"}),
        post("weekly without a day", {**least, "frequency": "weekly"}),
        post("monthly without a day", {**least, "frequency": "monthly"}),
        post("quarterly", {**least, "frequency": "quarterly", "day_of_month": 31}),
        post("an hour there is not", {**least, "time_of_day": "8:00"}, 422, by="python"),
        post("a day there is not", {**least, "day_of_week": 7}, 422, by="python"),
        post("no report", {}, 422, by="python"),
        post("the report of another", {"report_definition_id": ID.format(4)}, 404),
        post("the report of another, German", {"report_definition_id": ID.format(4)}, 404, headers=GERMAN),
        post("the report of another, an admin", {"report_definition_id": ID.format(4)}, who="admin"),
        post("an unknown report", {"report_definition_id": UNKNOWN}, 404),
        post("a foreign project", {**least, "project_id": "{foreign}"}, 404),
        post("a viewer", least, 403, by="python", who="viewer"),
        patch("every field", {key: value for key, value in every.items() if key != "report_definition_id"}),
        patch("the hour", {"time_of_day": "12:30"}),
        patch("the day", {"day_of_week": 0}),
        patch("the day to none", {"day_of_week": None}),
        patch("no hour is eight o'clock", {"time_of_day": None}),
        patch("nothing", {}, leaves={}),
        patch("to what it is", {"timezone": "Europe/Berlin", "enabled": True, "project_id": None}, leaves={}),
        patch("its recipients", {"recipients_json": [], "filter_overrides_json": {}}),
        patch("one of another", {"enabled": False}, 404, path=shared),
        patch("one of another, German", {"enabled": False}, 404, path=bens, headers=GERMAN),
        patch("one of another, an admin", {"enabled": False}, path=bens, who="admin"),
        patch("an unknown one", {"enabled": False}, 404, path=f"{SCHEDULES}/{UNKNOWN}"),
        patch("a foreign project", {"project_id": "{foreign}"}, 404),
        patch("an hour there is not", {"time_of_day": "noon"}, 422, by="python"),
        patch("a viewer", {"enabled": False}, 403, by="python", who="viewer"),
    ]


def snapshot_writes() -> list[Case]:
    made = {f"INSERT {PLAN}": 1, f"INSERT {REPORT}": 1}
    least = {"project_id": "{shared}"}
    every = {
        **least,
        "frequency": "monthly",
        "day_of_week": 2,
        "day_of_month": 30,
        "time_of_day": "06:15",
        "include_in_digest": True,
        "recipient_user_ids": ["{ann}", "{admin}", "{ann}"],
    }

    def file(name: str, body: dict, expect: int = 201, board: int = 402, leaves=made, **how) -> Case:
        how.setdefault("who", "manager")
        path = f"{DASHBOARDS}/{ID.format(board)}/snapshot-schedule"
        return write("POST", f"file a dashboard: {name}", path, body, expect, leaves if expect < 400 else None, **how)

    return [
        file("the least", least, check=lambda body: body["day_of_week"] == 0 and body["time_of_day"] == "07:00"),
        file(
            "every field", every, check=lambda body: body["day_of_week"] is None and len(body["recipients_json"]) == 3
        ),
        file("daily", {**least, "frequency": "daily", "day_of_month": 3}),
        file("twice, one report", least, again=201, leaves={f"INSERT {PLAN}": 2, f"INSERT {REPORT}": 1}),
        file("their own", least, board=405),
        file("one of their project", least, board=406),
        file("one of a foreign project", least, 404, board=407),
        file("one of another", least, 404, board=404),
        file("one of another, German", least, 404, board=404, headers=GERMAN),
        file("one of another, an admin", least, board=404, who="admin"),
        file("an unknown one", least, 404, board=499),
        file("for a foreign project", {"project_id": "{foreign}"}, 404),
        file("for somebody outside", {**least, "recipient_user_ids": ["{stranger}", "{ann}", UNKNOWN]}, 422),
        file(
            "for somebody outside, German",
            {**least, "recipient_user_ids": ["{stranger}"]},
            422,
            headers=GERMAN,
        ),
        file("quarterly", {**least, "frequency": "quarterly"}, 422, by="python"),
        file("without a project", {}, 422, by="python"),
        file("a viewer", least, 403, by="python", who="viewer"),
    ]


def widget_writes() -> list[Case]:
    made, changed = {f"INSERT {BOX}": 1}, {f"UPDATE {BOX}": 1}
    least = {"dashboard_id": MINE, "kpi_code": "cpi"}
    config = {
        "z": [1, {"y": None}],
        "gone": None,
        "drill_link": " /risks?open=1 ",
        "title": "Ä",
        "project_id": "p",
        "threshold": 5,
        "share": 0.25,
    }
    every = {
        **least,
        "widget_type": "gauge",
        "config_json": config,
        "position_x": -1,
        "position_y": 4,
        "width": 12,
        "height": 1,
        "order_seq": 7,
        "drill_path": {"to": "x", "by": 1},
    }
    bars = {"group_key": "by_role", "value_key": "hours", "max_bars": 50, "drill_param": "role", "title": None}
    one, bens = WIDGETS + ID.format(501), WIDGETS + ID.format(502)

    def post(name: str, body: dict, expect: int = 201, **how) -> Case:
        path = ROOT + "widgets"
        return write("POST", f"add a widget: {name}", path, body, expect, made if expect < 400 else None, **how)

    def patch(name: str, body: dict, expect: int = 200, path: str = one, leaves=changed, **how) -> Case:
        return write("PATCH", f"change a widget: {name}", path, body, expect, leaves if expect < 400 else None, **how)

    def configured(name: str, kind: str, config: dict, expect: int = 201, **how) -> Case:
        return post(name, {**least, "widget_type": kind, "config_json": config}, expect, **how)

    return [
        post("the least", least, check=lambda body: body["config_json"] == {} and body["drill_path"] is None),
        post("every field", every, check=lambda body: body["config_json"]["drill_link"] == "/risks?open=1"),
        configured("bars", "breakdown_bar", bars),
        configured(
            "bars, nothing said", "breakdown_bar", {}, check=lambda body: body["config_json"] == {"max_bars": 12}
        ),
        configured("a link that is blank", "pie", {"drill_link": "  "}),
        configured("a link elsewhere", "pie", {"drill_link": "//a.example"}, 422, by="python"),
        configured("too many bars", "breakdown_bar", {"max_bars": 51}, 422, by="python"),
        configured("a type there is not", "holders", {}, 422, by="python"),
        post("no indicator", {"dashboard_id": MINE}, 422),
        post("no indicator, German", {"dashboard_id": MINE, "kpi_code": ""}, 422, headers=GERMAN),
        post("too wide", {**least, "width": 13}, 422, by="python"),
        post("on the dashboard of another", {**least, "dashboard_id": BENS}, 404),
        post("on the dashboard of another, German", {**least, "dashboard_id": BENS}, 404, headers=GERMAN),
        post("on the dashboard of another, an admin", {**least, "dashboard_id": BENS}, who="admin"),
        post("on an unknown dashboard", {**least, "dashboard_id": UNKNOWN}, 404),
        post("a viewer", least, 403, by="python", who="viewer"),
        patch("every field", {key: value for key, value in every.items() if key != "dashboard_id"}),
        patch("its place", {"position_x": 2, "height": 3, "config_json": None}),
        patch("its type", {"widget_type": "breakdown_bar"}, check=lambda body: body["config_json"] == {"max_bars": 12}),
        patch("nothing", {}, leaves={}),
        patch("to what it is", {"widget_type": None, "kpi_code": "a.all", "drill_path": None}, leaves={}),
        patch("without an indicator", {"kpi_code": None}, 422),
        patch("without an indicator, German", {"kpi_code": None}, 422, headers=GERMAN),
        patch("a config refused", {"config_json": {"title": "x" * 121}}, 422, by="python"),
        patch("one of another", {"order_seq": 1}, 404, path=bens),
        patch("one of another, an admin", {"order_seq": 1}, path=bens, who="admin"),
        patch("an unknown one", {"order_seq": 1}, 404, path=WIDGETS + UNKNOWN),
        patch("a viewer", {"order_seq": 1}, 403, by="python", who="viewer"),
    ]


def set_writes() -> list[Case]:
    made, changed = {f"INSERT {MARK}": 1}, {f"UPDATE {MARK}": 1}
    least = {"name": " Norm ", "kpis": [f" {PRESET} ", "", PRESET]}
    cohort = {
        "project_ids": ["{shared}", "{mine}", "{shared}"],
        "clients": [" K-1 ", "K-1", " "],
        "statuses": ["active"],
        "period_start": "2026-01-01",
        "period_end": "2026-12-31",
    }
    every = {
        "name": "All",
        "description": "d",
        "scope": "shared",
        "kpis": [PRESET, "plant_hours_per_installed_unit"],
        "cohort": cohort,
        "statistic": "median",
        "min_projects": 0,
        "min_records": 1000000,
        "convert_units": False,
        "split_by": "country",
        "reporting_currency": "eur",
    }
    # Its indicator is one every installation has.
    one, old, bens = (f"{SETS}/{ID.format(number)}" for number in (605, 601, 602))
    unknown = {"name": "n", "kpis": [PRESET, "no such"]}

    def post(name: str, body: dict, expect: int = 201, **how) -> Case:
        return write("POST", f"save a set: {name}", SETS, body, expect, made if expect < 400 else None, **how)

    def patch(name: str, body: dict, expect: int = 200, path: str = one, leaves=changed, **how) -> Case:
        return write("PATCH", f"change a set: {name}", path, body, expect, leaves if expect < 400 else None, **how)

    return [
        post("the least", least, check=lambda body: (body["name"], body["kpis"]) == ("Norm", [PRESET])),
        post("every field", every, check=lambda body: body["reporting_currency"] == "EUR" and body["is_owner"]),
        post("an unknown indicator", unknown, 422),
        post("an unknown indicator, German", unknown, 422, headers=GERMAN),
        post("an indicator without a formula", {"name": "n", "kpis": ["cpi"]}, 422),
        post("a filter that does not fit", {**least, "cohort": {"row_filters": [{"field": "x"}]}}, 422, by="python"),
        post("a name of blanks", {**least, "name": "  "}, 422, by="python"),
        post("a period from its end", {**least, "cohort": {**cohort, "period_end": "2025-01-01"}}, 422, by="python"),
        post("a field there is not", {**least, "other": 1}, 422, by="python"),
        post("a currency there is not", {**least, "reporting_currency": ""}, 422, by="python"),
        post("a viewer", least, 403, by="python", who="viewer"),
        patch("every field", every),
        patch("the name", {"name": " New "}, check=lambda body: body["name"] == "New"),
        patch("its projects", {"cohort": {}}, check=lambda body: body["cohort"]["clients"] == []),
        patch("nothing", {}, leaves={}),
        patch("to what it is", {"kpis": [PRESET], "split_by": "", "reporting_currency": "", "name": None}, leaves={}),
        patch("an unknown indicator", {"kpis": ["no such"]}, 422),
        patch("an unknown indicator, German", {"kpis": ["no such"]}, 422, headers=GERMAN),
        patch("one with a filter that does not fit", {"name": "x"}, 422, path=old, by="python"),
        patch("a statistic there is not", {"statistic": "mode"}, 422, by="python"),
        patch("one of another", {"name": "x"}, 404, path=bens),
        patch("one of another, German", {"name": "x"}, 404, path=bens, headers=GERMAN),
        patch("one of another, an admin", {"name": "x"}, 404, path=bens, who="admin"),
        patch("an unknown one", {"name": "x"}, 404, path=f"{SETS}/{UNKNOWN}"),
        patch("a viewer", {"name": "x"}, 403, by="python", who="viewer"),
    ]


CASES += [*schedule_writes(), *snapshot_writes(), *widget_writes(), *set_writes()]
