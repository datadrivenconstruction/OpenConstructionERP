"""Quality: plans, inspections and hold points, non-conformances, punch items, audits, calibrations."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from generated.qms import CASES as GENERATED
from generated.qms import ROWS
from kit import UNKNOWN, Case, World, put

ROOT = "/api/v1/qms/"
PLAN, ITEM, INSPECTION = (f"oe_qms_{name}" for name in ("itp_plan", "itp_item", "inspection"))
CALIBRATION, RELEASE = "oe_qms_calibration", "oe_qms_hold_point_release"
SIGNATURE, ATTACHMENT = "oe_qms_inspection_signature", "oe_qms_inspection_attachment"
NCR, ACTION, PUNCH, AUDIT = (f"oe_qms_{name}" for name in ("ncr", "ncr_action", "punch_item", "audit"))
TEMPLATE, PLAN_TABLE = "oe_qms_itp_template", "oe_qms_itp_plan"
TRAIL = "oe_qms_audit_log"
FINDING = "oe_qms_audit_finding"
BOQ, POSITION, DOCUMENT, VARIATION = "oe_boq_boq", "oe_boq_position", "oe_documents_document", "oe_variations_order"
OTHERS = [TRAIL, POSITION, BOQ, DOCUMENT, VARIATION]
TABLES = list(dict.fromkeys([FINDING, ACTION, NCR, PUNCH, AUDIT, SIGNATURE, TEMPLATE, *OTHERS, *ROWS]))

MADE = "7c5e0000-0000-4000-8002-0000000000{:02d}"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
#: The forms a time is stored in.
TIMES = ("2026-05-06T07:08:09.001200+00:00", "2026-05-06T07:08:09+00:00", None, "2026-12-31T23:59:59.000000+00:00")

# The generator writes a made-up text where the application stores a time.
for at, row in enumerate(ROWS[INSPECTION]):
    row["scheduled_at"], row["performed_at"] = TIMES[at % 4], TIMES[(at + 1) % 4]
    row["status"] = ("passed", "in_progress", "scheduled", "failed", "passed")[at % 5]
for at, row in enumerate(ROWS[ITEM]):
    row["hold_witness_point"] = ("hold", "review", "witness", "hold", "hold")[at]
    row["control_point_name"] = f"Prüfpunkt {at}"
ROWS[ITEM][1]["predecessor_itp_item_id"] = ROWS[ITEM][0]["id"]
# One passed hold point stays without a release.
del ROWS[RELEASE][4]

PLANS = [row["id"] for row in ROWS[PLAN]]
ITEMS = [row["id"] for row in ROWS[ITEM]]
INSPECTIONS = [row["id"] for row in ROWS[INSPECTION]]
CALIBRATIONS = [row["id"] for row in ROWS[CALIBRATION]]
# The generated cases of what belongs to an inspection or a plan name the row itself as its parent.
MISNAMED = ("list_inspection_evidence:", "get_hold_point_release:", "list_itp_items:")
LISTED = [case for case in GENERATED if not case.name.startswith(MISNAMED)]
#: Of a shared, the own, a foreign, an archived project.
PLACES = ("shared", "own", "foreign", "archived")


A_TEMPLATE = MADE.format(40)
PROJECTS = ("own", "shared", "company", "foreign", "archived")


async def to_write(world: World) -> None:
    """Records to change. Their states are ones the register cases do not count."""
    stamps = {"created_at": START, "updated_at": START}
    for project in PROJECTS:
        of = {"project_id": world.projects[project], **stamps}
        for name, status in (("punch", "assigned"), ("shut", "closed")):
            world.objects[f"{name}_{project}"] = await world.add(
                PUNCH,
                title="Riegel",
                status=status,
                severity="minor",
                source="manual",
                photos_json="[]",
                **of,
            )
        for name, status in (("audit", "in_progress"), ("ended", "closed")):
            world.objects[f"{name}_{project}"] = await world.add(AUDIT, audit_type="internal", status=status, **of)
        world.objects[f"insp_{project}"] = await world.add(
            INSPECTION, status="in_progress", photos_json="[]", attachment_document_ids="[]", **of
        )
        ncr = world.objects[f"ncr_{project}"] = await world.add(
            NCR,
            title="Fleck",
            description="nass",
            severity="major",
            status="under_review",
            cost_impact_currency="",
            raised_at=TIMES[0],
            raised_by=world.people["ann"],
            **of,
        )
        for name, state in (("act", "assigned"), ("acted", "done")):
            world.objects[f"{name}_{project}"] = await world.add(
                ACTION, ncr_id=ncr, description=name, status=state, **stamps
            )
        for name, state, steps in (("over", "closed", 1), ("waiting", "action_pending", 1), ("fresh", "open", 0)):
            if name == "fresh" and project == "shared":
                continue  # the register cases count the open ones of the shared project
            ncr = world.objects[f"{name}_{project}"] = await world.add(
                NCR,
                title=name,
                description="nass",
                severity="major",
                status=state,
                cost_impact_currency="",
                raised_at=TIMES[0],
                raised_by=world.people["ann"],
                **of,
            )
            if steps:
                world.objects[f"{name}_step_{project}"] = await world.add(
                    ACTION, ncr_id=ncr, description="last", status="assigned", **stamps
                )
        world.objects[f"signed_{project}"] = await world.add(
            INSPECTION, status="failed", photos_json="[]", attachment_document_ids="[]", **of
        )
        world.objects[f"cal_{project}"] = await world.add(
            CALIBRATION,
            instrument_id="W-1",
            instrument_name="Laser",
            instrument_type="writing",
            calibration_date=START.date(),
            valid_until=START.date().replace(year=2099),
            status="valid",
            **of,
        )
    world.objects["cal_none"] = await world.add(
        CALIBRATION,
        instrument_id="W-0",
        instrument_name="Waage",
        instrument_type="writing",
        calibration_date=START.date(),
        valid_until=START.date().replace(year=2099),
        status="valid",
        **stamps,
    )
    # The same template for every project that takes a copy.
    world.objects.update({f"tpl_id_{project}": A_TEMPLATE for project in PROJECTS})
    await world.add(
        TEMPLATE,
        id=A_TEMPLATE,
        csi_division="03",
        work_type="writing",
        name="Beton",
        items_json='[{"control_point_name": "a"}]',
        is_active=True,
        version=2,
        **stamps,
    )


(PLAN_A, ITEM_A, ITEM_B, ITEM_C, PLAN_SHUT, ITEM_SHUT, PLAN_AWAY) = (MADE.format(at) for at in range(50, 57))
(POS_OWN, POS_AWAY, DOC_OWN, DOC_AWAY, VAR_OWN, VAR_AWAY) = (MADE.format(at) for at in range(57, 63))


async def to_link(world: World) -> None:
    """Plans of their own and what other modules hold, all in projects no register case counts."""
    stamps = {"created_at": START, "updated_at": START}
    for plan, place, status in (
        (PLAN_A, "own", "draft"),
        (PLAN_SHUT, "own", "closed"),
        (PLAN_AWAY, "foreign", "draft"),
    ):
        await world.add(
            PLAN, id=plan, project_id=world.projects[place], name="P", work_type="w", status=status, version=1, **stamps
        )
    for item, plan, after in (
        (ITEM_A, PLAN_A, None),
        (ITEM_B, PLAN_A, ITEM_A),
        (ITEM_C, PLAN_A, None),
        (ITEM_SHUT, PLAN_SHUT, None),
    ):
        await world.add(
            ITEM,
            id=item,
            itp_plan_id=plan,
            sequence=1,
            control_point_name="c",
            hold_witness_point="review",
            signatories_required=1,
            predecessor_itp_item_id=after,
            **stamps,
        )
    for position, document, variation, place in (
        (POS_OWN, DOC_OWN, VAR_OWN, "own"),
        (POS_AWAY, DOC_AWAY, VAR_AWAY, "foreign"),
    ):
        project = world.projects[place]
        boq = await world.fill(BOQ, project_id=project)
        await world.fill(POSITION, id=position, boq_id=boq)
        await world.fill(DOCUMENT, id=document, project_id=project)
        await world.fill(VARIATION, id=variation, project_id=project, code=f"VO-Q-{place}")


async def to_tell(world: World) -> None:
    """Records whose change is told to other modules, one of each kind in every project."""
    stamps = {"created_at": START, "updated_at": START}
    objects = world.objects
    point = {"control_point_name": "Bewehrung", "signatories_required": 1, "sequence": 1, **stamps}
    for project in PROJECTS:
        of = {"project_id": world.projects[project], **stamps}
        plan = objects[f"plan_{project}"] = await world.add(
            PLAN, name="Decke", work_type="concrete", status="draft", version=1, **of
        )
        item = await world.add(ITEM, itp_plan_id=plan, hold_witness_point="witness", **point)
        objects[f"item_{project}"] = item
        # The register cases count the passed ones of the shared project, which has a free one already.
        objects[f"held_{project}"] = (
            INSPECTIONS[4]
            if project == "shared"
            else await world.add(
                INSPECTION, itp_item_id=item, status="passed", photos_json="[]", attachment_document_ids="[]", **of
            )
        )
        objects[f"solved_{project}"] = ncr = await world.add(
            NCR,
            title="Naht",
            description="offen",
            severity="major",
            status="verifying",
            cost_impact_currency="EUR",
            cost_impact_amount=Decimal("12.50"),
            raised_at=TIMES[0],
            raised_by=world.people["ann"],
            **of,
        )
        for name in ("a", "b"):
            await world.add(ACTION, ncr_id=ncr, description=name, status="done", **stamps)
        objects[f"fixed_{project}"] = await world.add(
            PUNCH,
            title="Tuer",
            status="ready_for_inspection",
            severity="minor",
            source="manual",
            photos_json="[]",
            **of,
        )
        objects[f"supplied_{project}"] = await world.add(
            AUDIT, audit_type="supplier", status="in_progress", overall_rating=3, **of
        )
    own = {"project_id": world.projects["own"], **stamps}
    objects["bare_plan"] = await world.add(PLAN, name="leer", work_type="w", status="draft", version=1, **own)
    objects["old_plan"] = await world.add(PLAN, name="alt", work_type="w", status="superseded", version=1, **own)
    passed = {"status": "passed", "photos_json": "[]", "attachment_document_ids": "[]"}
    look = await world.add(ITEM, itp_plan_id=objects["old_plan"], hold_witness_point="review", **point)
    objects["looked"] = await world.add(INSPECTION, itp_item_id=look, **passed, **own)
    hold = await world.add(ITEM, itp_plan_id=objects["old_plan"], hold_witness_point="hold", **point)
    objects["unpassed"] = await world.add(INSPECTION, itp_item_id=hold, **{**passed, "status": "failed"}, **own)
    for name, status, steps in (
        ("undone", "verifying", ("done", "assigned")),
        ("stepless", "verifying", ()),
        ("dropped", "cancelled", ("done",)),
        ("early", "action_pending", ("done",)),
    ):
        objects[name] = ncr = await world.add(
            NCR, title=name, description="d", severity="major", status=status, cost_impact_currency="", **own
        )
        for state in steps:
            await world.add(ACTION, ncr_id=ncr, description="s", status=state, **stamps)
    for name, items, active in (("retired", [], False), ("full", FULL, True), ("odd", ODD, True)):
        objects[name] = await world.add(
            TEMPLATE,
            csi_division="03",
            work_type="writing",
            name=name,
            items_json=json.dumps(items),
            is_active=active,
            version=5,
            **stamps,
        )


FULL = [
    {
        "sequence": 2,
        "control_point_name": "Schalung ü",
        "criteria": "c",
        "frequency": "f",
        "method": "m",
        "acceptance_criteria": "a",
        "hold_witness_point": "hold",
        "responsible_role": "qa",
        "signatories_required": 3,
    },
    {"sequence": None, "control_point_name": "b", "hold_witness_point": "", "signatories_required": 0},
]
ODD = [{"sequence": "7", "control_point_name": "c"}]


async def seed(world: World) -> None:
    await put(world, ROWS)
    await to_write(world)
    await to_link(world)
    await to_tell(world)
    # A hold point nobody has scheduled, and one whose inspection is still to come.
    for at, name in ((0, "leer"), (1, "offen")):
        await world.add(
            ITEM,
            id=MADE.format(at),
            itp_plan_id=PLANS[0],
            sequence=20 + at,
            control_point_name=name,
            hold_witness_point="hold",
            signatories_required=2,
            predecessor_itp_item_id=ITEMS[3] if at else None,
        )
    await put(world, {INSPECTION: [{**ROWS[INSPECTION][2], "id": MADE.format(2), "itp_item_id": MADE.format(1)}]})

    for at in range(3):
        await world.add(
            SIGNATURE,
            inspection_id=INSPECTIONS[0],
            signer_user_id=world.people["ann"],
            signer_role=f"role {at}",
            signature_method="typed",
            signed_at=TIMES[at],
            timestamp_utc=TIMES[at],
            comments="ü" if at else None,
            created_at=START + timedelta(minutes=at),
        )
    for at, place in enumerate(PLACES * 2):
        severity, status = ("minor", "major", "critical")[at % 3], "closed" if at >= 4 else "open"
        ncr = await world.add(
            NCR,
            id=MADE.format(10 + at),
            project_id=world.projects[place],
            title=f"Riss {at}",
            description="Überdeckung zu gering",
            severity=severity,
            status=status,
            cost_impact_currency="EUR" if at % 2 else "",
            cost_impact_amount=(None, Decimal("0.00"), Decimal("1234.50"), Decimal("7"))[at % 4],
            raised_at=TIMES[at % 4],
            raised_by=world.people["ann"],
            created_at=START + timedelta(minutes=at),
        )
        for number in range(2 if at < 4 else 0):
            await world.add(
                ACTION,
                ncr_id=ncr,
                description=f"step {number}",
                status="open",
                due_date=TIMES[number],
                completed_at=TIMES[3 - number],
                created_at=START + timedelta(minutes=number),
            )
        await world.add(
            PUNCH,
            project_id=world.projects[place],
            title=f"Fuge {at}",
            status=status,
            severity=severity,
            source="manual",
            photos_json=json.dumps([{"b": 1, "a": "ü"}] if at % 2 else []),
            due_date=TIMES[at % 4],
            raised_at=TIMES[(at + 1) % 4],
            created_at=START + timedelta(minutes=at),
        )
        await world.add(
            AUDIT,
            project_id=world.projects[place],
            audit_type="internal",
            status="closed" if at >= 4 else "planned",
            planned_date=TIMES[at % 4],
            overall_rating=None if at % 2 else 4,
            created_at=START + timedelta(minutes=at),
        )


MONEY = "SELECT currency, fx_rates::text FROM oe_projects_project WHERE id = $1"
RATES = [
    {"code": " usd", "rate": "0.5"},
    {"code": "USD", "rate": " 0.925 "},
    {"code": "GBP", "rate": 1.17},
    {"code": "CHF", "rate": "0"},
    {"code": None, "rate": "3"},
    {"code": "PLN"},
    "none",
]
#: What was recorded for the open items of the own project.
REWORK = (
    ("120.50", "EUR"),
    (" 30 ", "eur"),
    ("7.125", "USD"),
    (None, "EUR"),
    ("", "EUR"),
    ("viel", "EUR"),
    ("NaN", "EUR"),
)
KEPT: dict[str, tuple] = {}


async def arrive(world: World) -> None:
    """The money of two projects: the own one has rates, the archived one a currency of its own."""
    mine, own = world.projects["mine"], world.projects["own"]
    for project, currency, rates in ((mine, "EUR", RATES), (own, "", [])):
        KEPT[project] = tuple(await world.db.fetchrow(MONEY, project))
        await world.db.execute(
            "UPDATE oe_projects_project SET currency = $1, fx_rates = $2 WHERE id = $3",
            currency,
            json.dumps(rates),
            project,
        )
    for project, amount, currency in (*((mine, *row) for row in REWORK), (own, "5.10", "USD"), (own, "5", "EUR")):
        await world.fill(
            "oe_punchlist_item",
            project_id=project,
            title="Riss",
            status="open",
            priority="low",
            rework_cost=amount,
            rework_cost_currency=currency,
            photos="[]",
        )
    await world.fill(
        "oe_punchlist_item", project_id=mine, title="fertig", status="verified", rework_cost="99", photos="[]"
    )
    for amount, currency, status in (
        ("100.00", "EUR", "open"),
        ("200.00", "usd", "open"),
        ("10.00", "USD", "closed"),
        ("3.33", "", "open"),
        ("50.00", "CHF", "open"),
        ("0.00", "JPY", "open"),
        ("1.00", "PLN", "open"),
        ("20.00", "GBP", "open"),
        ("999.00", "EUR", "cancelled"),
        (None, "SEK", "open"),
    ):
        await world.fill(
            NCR,
            project_id=mine,
            title="Kosten",
            severity="minor",
            status=status,
            cost_impact_currency=currency,
            cost_impact_amount=amount and Decimal(amount),
        )
    for status in ("open", "open", "closed", "rejected"):
        await world.fill(PUNCH, project_id=mine, title="Fuge", status=status, severity="minor", source="manual")


async def leave(world: World) -> None:
    for project, kept in KEPT.items():
        await world.db.execute(
            "UPDATE oe_projects_project SET currency = $1, fx_rates = $2 WHERE id = $3", *kept, project
        )
    KEPT.clear()
    places = [world.projects["mine"], world.projects["own"]]
    await world.db.execute("DELETE FROM oe_punchlist_item WHERE project_id = ANY($1)", places)
    for table in (NCR, PUNCH):
        await world.db.execute(f"DELETE FROM {table} WHERE project_id = $1", places[0])


def size(count: int):  # noqa: ANN201
    return lambda body: len(body if isinstance(body, list) else body["items"]) == count


def records(what: str, path: str, own: str, foreign: str, archived: str, shared: str) -> list[Case]:
    """One record of each project, and who may read it."""
    return [
        Case(f"{what}, of a shared project", shared),
        Case(f"{what}, of the own project", own, who="lead"),
        Case(f"{what}, of a foreign project", foreign, who="stranger", expect=404),
        Case(f"{what}, of another member of a company", foreign, who="lead", expect=404),
        Case(f"{what}, of the default company", foreign, who="clerk"),
        Case(f"{what}, of a foreign project, administrator", foreign, who="admin"),
        Case(f"{what}, of an archived project", archived, who="lead"),
        Case(f"{what}, no sign-in", foreign, who=None, expect=401),
        Case(f"{what}, a role that is none", shared, who="nobody", expect=403),
        Case(f"{what}, unknown", path.format(UNKNOWN), expect=404, by="python"),
        Case(f"{what}, an id that is none", path.format("nothing"), expect=0, by="python"),
    ]


def of_each(what: str, path: str, ids: list[str]) -> list[Case]:
    shared, own, foreign, archived = (path.format(one) for one in ids)
    return records(what, path, own, foreign, archived, shared)


def register(path: str, state: str, count: int) -> list[Case]:
    what, path = path.split("/")[-1], path + "?project_id={shared}"
    return [
        Case(f"{what} by state", f"{path}&status={state}", check=size(count)),
        Case(f"{what}, a page", path + "&limit=1&offset=1", check=size(1)),
        Case(f"{what}, a page after the end", path + "&offset=100000", check=size(0)),
        Case(f"{what}, German", path, headers={"Accept-Language": "de"}),
        *(
            Case(f"{what} with {query}", f"{path}&{query}", expect=422, by="python")
            for query in ("limit=0", "limit=201", "offset=-1", "status=nothing", "status=")
        ),
    ]


def gate(item: int | str, satisfied: bool, plan: int = 0) -> Case:
    item_id = ITEMS[item] if isinstance(item, int) else item
    return Case(
        f"gate of item {item}",
        f"{ROOT}itp-plans/{PLANS[plan]}/items/{item_id}/gate-status",
        check=lambda body: body["satisfied"] is satisfied,
    )


def blocked(reason: str | None):  # noqa: ANN201
    return lambda body: body["blocking_reason"] == reason


ONE = ROOT + "inspections/{}"
NCR_PATH = ROOT + "ncrs/{}"
OF_PLACES = [INSPECTIONS[at] for at in (0, 5, 10, 15)]
ITEMS_OF = ROOT + "itp-plans/{}/items"
CAL = ROOT + "calibrations"

CASES = [
    *LISTED,
    *register(ROOT + "inspections", "passed", 2),
    *register(ROOT + "ncrs", "open", 1),
    *register(ROOT + "punch-items", "open", 1),
    *register(ROOT + "audits", "planned", 1),
    Case("ncrs by severity", ROOT + "ncrs?project_id={shared}&severity=minor", check=size(1)),
    Case("ncrs by both", ROOT + "ncrs?project_id={shared}&severity=minor&status=closed"),
    Case("ncrs, bad severity", ROOT + "ncrs?project_id={shared}&severity=x", expect=422, by="python"),
    *of_each("inspection", ONE, OF_PLACES),
    *of_each("signatures", ONE + "/signatures", OF_PLACES),
    *of_each("hold point", ONE + "/hold-point-status", OF_PLACES),
    *of_each("ncr", NCR_PATH, [MADE.format(at) for at in (10, 11, 12, 13)]),
    *of_each("actions", NCR_PATH + "/actions", [MADE.format(at) for at in (10, 11, 12, 13)]),
    *of_each("plan items", ITEMS_OF, [PLANS[at] for at in (0, 5, 10, 15)]),
    *of_each("evidence", ONE + "/evidence", OF_PLACES),
    Case("signatures, three", ONE.format(INSPECTIONS[0]) + "/signatures", check=lambda b: b["collected"] == 3),
    Case("signatures without an item", ONE.format(INSPECTIONS[1]) + "/signatures", check=lambda b: b["required"] == 1),
    Case("hold point free", ONE.format(INSPECTIONS[0]) + "/hold-point-status", check=blocked(None)),
    Case(
        "hold point blocked",
        ONE.format(MADE.format(2)) + "/hold-point-status",
        check=blocked("Predecessor hold point 'Prüfpunkt 3' has not passed yet"),
    ),
    Case("hold point without item", ONE.format(INSPECTIONS[1]) + "/hold-point-status"),
    gate(0, True),
    gate(1, True, 1),
    gate(2, False, 2),
    gate(3, False, 3),
    gate(4, False, 4),
    gate(MADE.format(0), False),
    gate(MADE.format(1), False),
    Case(
        "gate, item of another plan",
        f"{ROOT}itp-plans/{PLANS[0]}/items/{ITEMS[1]}/gate-status",
        expect=404,
        by="python",
    ),
    Case("gate, unknown item", f"{ROOT}itp-plans/{PLANS[0]}/items/{UNKNOWN}/gate-status", expect=404, by="python"),
    Case(
        "gate of a foreign plan",
        f"{ROOT}itp-plans/{PLANS[10]}/items/{ITEMS[0]}/gate-status",
        who="stranger",
        expect=404,
    ),
    Case("release", ONE.format(INSPECTIONS[0]) + "/release"),
    Case("release of a foreign project", ONE.format(INSPECTIONS[0]) + "/release", who="stranger", expect=404),
    Case("no release", ONE.format(INSPECTIONS[4]) + "/release", expect=404, by="python"),
    Case("calibrations of a project", CAL + "?project_id={shared}", check=size(5)),
    Case("calibrations by state", CAL + "?project_id={shared}&status=expired", check=size(0)),
    Case("calibrations, a page", CAL + "?project_id={shared}&limit=2&offset=1", check=size(2)),
    Case("calibrations of a foreign project", CAL + "?project_id={foreign}", who="stranger", expect=404),
    Case("calibrations, a role that is none", CAL + "?project_id={shared}", who="nobody", expect=403),
    Case("calibrations without a project", CAL, expect=400, by="python"),
    Case("calibration of the company", f"{CAL}/{CALIBRATIONS[0]}"),
    Case("calibration of no project, by a stranger", f"{CAL}/{CALIBRATIONS[1]}", who="stranger"),
    Case("calibration of a project, by a stranger", f"{CAL}/{CALIBRATIONS[0]}", who="stranger", expect=404),
    Case("yield", ROOT + "reports/first-pass-yield?project_id={shared}", check=lambda b: b["first_pass_yield"] == 0.25),
    *(
        Case(f"{path}{query}", f"{ROOT}reports/{path}?project_id={{mine}}{query}")
        for path in ("copq", "copq-detailed")
        for query in ("", "&currency=EUR", "&currency=%20usd%20", "&currency=XYZ", "&currency=%20", "&currency=")
    ),
    Case(
        "poor quality",
        ROOT + "reports/copq?project_id={mine}",
        check=lambda b: (
            b["rework_cost_estimate"] == "150.50"
            and b["ncr_unconverted_currencies"] == ["CHF", "PLN"]
            and (b["rework_priced_count"], b["rework_unpriced_count"], b["rework_unreadable_count"]) == (3, 2, 2)
            and b["ncr_cost_total"] == "320.98000"
        ),
    ),
    Case(
        "poor quality, no currency",
        ROOT + "reports/copq?project_id={own}",
        who="lead",
        check=lambda b: b["rework_cost_basis"] == "currency_unknown",
    ),
    Case("poor quality, nothing recorded", ROOT + "reports/copq-detailed?project_id={company}", who="lead"),
    Case("poor quality of a foreign project", ROOT + "reports/copq?project_id={mine}", who="stranger", expect=404),
    Case("poor quality, a role that is none", ROOT + "reports/copq?project_id={mine}", who="nobody", expect=403),
    *(
        Case(f"poor quality with {query}", f"{ROOT}reports/copq-detailed?project_id={{mine}}&{query}", **how)
        for query, how in (
            ("rework_cost_per_punch=12.50", {"check": lambda b: b["rework_cost_estimate"] == "25.00"}),
            ("rework_cost_per_punch=0", {"check": lambda b: b["rework_cost_basis"] == "override"}),
            ("warranty_cost=0.00&delay_penalty_cost=007.5", {"check": lambda b: b["warranty_cost"] == "0"}),
            ("warranty_cost=1e3", {"by": "python"}),
            ("warranty_cost=-1", {"by": "python", "expect": 422}),
            ("delay_penalty_cost=viel", {"by": "python", "expect": 422}),
        )
    ),
    Case("yield of nothing", ROOT + "reports/first-pass-yield?project_id={company}", who="lead"),
]

EMPTY = [
    Case(f"no {what}", f"{ROOT}{what}?project_id={{shared}}", check=size(0))
    for what in ("inspections", "ncrs", "punch-items", "audits", "itp-plans", "calibrations")
] + [Case("no templates", ROOT + "itp-templates", check=size(0))]


TEMPLATES, AUDITS, PUNCHES, PLANNED = (ROOT + name for name in ("itp-templates", "audits", "punch-items", "itp-plans"))
TEMPLATE_AT, AUDIT_AT = f"{TEMPLATES}/{A_TEMPLATE}", AUDITS + "/{audit_shared}"
PUNCH_AT, CAL_AT = PUNCHES + "/{punch_shared}", CAL + "/{cal_shared}"
ASSIGN = PUNCH_AT + "/assign?assigned_to=" + UNKNOWN

# The first case of these is a plan of the lead, which the people of the standard cases may not open.
BASE = {
    "POST " + ROOT + "itp-plans/{plan_id}/items": ROOT + "itp-plans/{plan_shared}/items",
    "PATCH " + ROOT + "itp-plans/{plan_id}/items/{item_id}/link-spec": ROOT
    + "itp-plans/{plan_shared}/items/{item_shared}/link-spec",
    "PATCH " + ROOT + "ncrs/{ncr_id}": ROOT + "ncrs/{ncr_shared}",
    "POST " + ROOT + "inspections/{inspection_id}/attach-evidence": ROOT + "inspections/{insp_shared}/attach-evidence",
}
RECORDS = {
    ROOT + "audits/{audit_id}": "audit",
    "PATCH " + ROOT + "punch-items/{punch_id}": "punch",
    ROOT + "punch-items/{punch_id}/assign": "punch",
    "PATCH " + ROOT + "calibrations/{cal_id}": "cal",
    "PATCH " + ROOT + "inspections/{inspection_id}": "insp",
    "POST " + ROOT + "ncrs/{ncr_id}/actions": "ncr",
    "DELETE " + ROOT + "calibrations/{cal_id}": "cal",
    "POST " + ROOT + "inspections/{inspection_id}/attach-evidence": "insp",
    "PATCH " + ROOT + "ncrs/{ncr_id}": "ncr",
    ROOT + "itp-plans/{plan_id}/activate": "plan",
    "POST " + ROOT + "inspections/{inspection_id}/release": "held",
    ROOT + "ncrs/{ncr_id}/close": "solved",
    ROOT + "punch-items/{punch_id}/close": "fixed",
    ROOT + "audits/{audit_id}/findings": "audit",
    ROOT + "audits/{audit_id}/complete": "audit",
    ROOT + "audits/{audit_id}/link-subcontractor": "supplied",
}
QUERY = {
    ROOT + "punch-items/{punch_id}/assign": "?assigned_to=" + UNKNOWN,
    ROOT + "audits/{audit_id}/link-subcontractor": "?subcontractor_id=" + UNKNOWN,
}
NEW_PLAN = {"project_id": "{shared}", "name": "Plan", "work_type": "concrete"}
NEW_TEMPLATE = {"csi_division": "09", "work_type": "writing", "name": "Putz"}
NEW_AUDIT = {"project_id": "{shared}", "planned_date": "2026-03-04T08:30:00Z"}
NEW_CALIBRATION = {
    "project_id": "{shared}",
    "instrument_id": "N-1",
    "instrument_name": "Level",
    "instrument_type": "writing",
    "calibration_date": "2026-01-01",
    "valid_until": "2027-01-01",
}
BODY = {
    "POST " + PLANNED: {**NEW_PLAN, "project_id": "{project_id}"},
    "POST " + TEMPLATES: NEW_TEMPLATE,
    "PATCH " + TEMPLATES + "/{tpl_id}": {"name": "Beton C30"},
    "POST " + AUDITS: {**NEW_AUDIT, "project_id": "{project_id}"},
    "PATCH " + AUDITS + "/{audit_id}": {"audit_scope": "Los 1"},
    "PATCH " + PUNCHES + "/{punch_id}": {"title": "Riegel fest"},
    "POST " + CAL: NEW_CALIBRATION,
    "PATCH " + CAL + "/{cal_id}": {"notes": "ok"},
    "POST " + ROOT + "inspections": {"project_id": "{project_id}"},
    "PATCH " + ROOT + "inspections/{inspection_id}": {"notes": "ok"},
    "POST " + ROOT + "ncrs/{ncr_id}/actions": {"description": "Abdichten"},
    "POST " + ROOT + "itp-plans/{plan_id}/items": {"control_point_name": "Stoss"},
    "PATCH " + ROOT + "itp-plans/{plan_id}/items/{item_id}/link-spec": {"csi_section_ref": "03 30"},
    "POST " + ROOT + "inspections/{inspection_id}/attach-evidence": {"document_id": UNKNOWN},
    "PATCH " + ROOT + "ncrs/{ncr_id}": {"title": "Fleck"},
    "POST " + TEMPLATES + "/{tpl_id}/clone": {"project_id": "{project_id}"},
    "POST " + ROOT + "inspections/{inspection_id}/release": {"justification": "geprüft"},
    "POST " + ROOT + "ncrs": {"project_id": "{project_id}", "title": "Riss", "description": "Wand"},
    "POST " + PUNCHES: {"project_id": "{project_id}", "title": "Leiste"},
    "POST " + AUDITS + "/{audit_id}/findings": {"description": "Ordner fehlt"},
}


def made(table: str, count: int = 1) -> dict[str, int]:
    return {f"INSERT {table}": count}


def changed(table: str, count: int = 1) -> dict[str, int]:
    return {f"UPDATE {table}": count}


def gone(table: str) -> dict[str, int]:
    return {f"DELETE {table}": 1}


def write(method: str, name: str, path: str, expect: int, body: object = None, **how: object) -> Case:
    how.setdefault("leaves", {})
    how.setdefault("who", "manager")
    return Case(name, path, method=method, expect=expect, body=body, **how)


def create(what: str, path: str, table: str, base: dict, name: str, body: dict, expect: int = 201, **how) -> Case:  # noqa: ANN003
    if expect == 201 and how.keys().isdisjoint(("again", "together")):
        how.setdefault("leaves", made(table))
    return write("POST", f"{what}, {name}", path, expect, {**base, **body}, **how)


def edit(name: str, path: str, table: str, body: object, expect: int = 200, **how) -> Case:  # noqa: ANN003
    if expect == 200 and body and "again" not in how:
        how.setdefault("leaves", changed(table))
    return write("PATCH", name, path, expect, body, **how)


def delete(name: str, path: str, table: str, expect: int = 204, **how) -> Case:  # noqa: ANN003
    if expect == 204 and "together" not in how:
        how.setdefault("leaves", gone(table))
    return write("DELETE", name, path, expect, **how)


def a_plan(name: str, body: dict, expect: int = 201, **how) -> Case:  # noqa: ANN003
    return create("a plan", PLANNED, PLAN_TABLE, NEW_PLAN, name, body, expect, **how)


def a_template(name: str, body: dict, expect: int = 201, **how) -> Case:  # noqa: ANN003
    return create("a template", TEMPLATES, TEMPLATE, NEW_TEMPLATE, name, body, expect, **how)


def an_audit(name: str, body: dict, expect: int = 201, **how) -> Case:  # noqa: ANN003
    return create("an audit", AUDITS, AUDIT, NEW_AUDIT, name, body, expect, **how)


def a_calibration(name: str, body: dict, expect: int = 201, **how) -> Case:  # noqa: ANN003
    return create("a calibration", CAL, CALIBRATION, NEW_CALIBRATION, name, body, expect, **how)


WRITES = [
    a_plan("the defaults", {}, check=lambda body: (body["status"], body["version"]) == ("draft", 1)),
    a_plan("every field", {"name": " Ü ", "wbs_ref": "1.2", "status": "active", "version": 7}),
    a_plan("version zero", {"version": 0}, 422, by="python"),
    a_plan("a foreign project", {"project_id": "{foreign}"}, 404, who="stranger"),
    a_plan("sent twice", {}, again=201, leaves=made(PLAN_TABLE, 2)),
    a_plan("sent at once", {}, together=4, leaves=made(PLAN_TABLE, 4)),
    a_template("the defaults", {}, check=lambda body: body["items_json"] == [] and body["is_active"]),
    a_template(
        "every field",
        {
            "description": " d ",
            "standard_ref": "EN",
            "is_active": False,
            "version": 3,
            "items": [
                {"control_point_name": " Ü "},
                {
                    "sequence": 4,
                    "control_point_name": "b",
                    "criteria": None,
                    "frequency": " f ",
                    "method": "m",
                    "acceptance_criteria": "a",
                    "hold_witness_point": "hold",
                    "responsible_role": "qa",
                    "signatories_required": 10,
                    "other": 1,
                },
            ],
        },
    ),
    a_template("an item without a name", {"items": [{}]}, 422, by="python"),
    a_template(
        "too many signatures", {"items": [{"control_point_name": "a", "signatories_required": 11}]}, 422, by="python"
    ),
    a_template("sent at once", {}, together=4, leaves=made(TEMPLATE, 4)),
    edit("a template", TEMPLATE_AT, TEMPLATE, {"name": "N", "description": None, "is_active": False, "version": 4}),
    edit("a template, its items", TEMPLATE_AT, TEMPLATE, {"items": [{"control_point_name": "c"}]}),
    edit("a template, items that are null", TEMPLATE_AT, TEMPLATE, {"items": None}, leaves={}),
    edit("a template, nothing", TEMPLATE_AT, TEMPLATE, {}),
    edit("a template, a null name", TEMPLATE_AT, TEMPLATE, {"name": None}, 0, by="python"),
    edit("a template, unknown", f"{TEMPLATES}/{UNKNOWN}", TEMPLATE, {"name": "x"}, 404),
    edit(
        "a template, unknown, German",
        f"{TEMPLATES}/{UNKNOWN}",
        TEMPLATE,
        {"name": "x"},
        404,
        headers={"Accept-Language": "de"},
    ),
    edit("a template, at once", TEMPLATE_AT, TEMPLATE, {"version": 5}, together=4),
    delete("a template", TEMPLATE_AT, TEMPLATE),
    delete("a template, unknown", f"{TEMPLATES}/{UNKNOWN}", TEMPLATE, 404),
    delete("a template, twice", TEMPLATE_AT, TEMPLATE, again=404),
    delete("a template, at once", TEMPLATE_AT, TEMPLATE, 0, together=4, statuses=(204, 404), leaves=gone(TEMPLATE)),
    an_audit("the defaults", {}, check=lambda body: (body["status"], body["audit_type"]) == ("planned", "internal")),
    an_audit(
        "every field",
        {
            "audit_type": "supplier",
            "planned_date": "2026-03-04T08:30:05.25+00:00",
            "auditor_user_id": UNKNOWN,
            "audit_scope": " s ",
            "standard_ref": "ISO 9001",
        },
    ),
    an_audit("a time of another zone", {"planned_date": "2026-03-04T08:30:00+02:00"}, by="python"),
    an_audit("no such type", {"audit_type": "x"}, 422, by="python"),
    an_audit("a foreign project", {"project_id": "{foreign}"}, 404, who="stranger"),
    an_audit("sent at once", {}, together=4, leaves=made(AUDIT, 4)),
    edit(
        "an audit",
        AUDIT_AT,
        AUDIT,
        {
            "audit_type": "external",
            "planned_date": "2026-01-02T03:04:05.000000Z",
            "performed_at": None,
            "auditor_user_id": None,
            "audit_scope": None,
            "standard_ref": "x",
            "status": "closed",
            "overall_rating": 5,
        },
    ),
    edit("an audit, its own state", AUDIT_AT, AUDIT, {"status": "in_progress"}),
    edit("an audit, nothing", AUDIT_AT, AUDIT, {}),
    edit("an audit completed by an edit", AUDIT_AT, AUDIT, {"status": "completed"}, 400),
    edit("an audit back to planned", AUDIT_AT, AUDIT, {"status": "planned"}, 400),
    edit("a closed audit", AUDITS + "/{ended_shared}", AUDIT, {"audit_scope": "x"}, 400),
    edit(
        "a closed audit, German",
        AUDITS + "/{ended_shared}",
        AUDIT,
        {"audit_scope": "x"},
        400,
        headers={"Accept-Language": "de"},
    ),
    edit("a closed audit opened again", AUDITS + "/{ended_shared}", AUDIT, {"status": "planned"}, 400),
    edit("an audit, a rating too high", AUDIT_AT, AUDIT, {"overall_rating": 6}, 422, by="python"),
    edit("an audit, unknown", f"{AUDITS}/{UNKNOWN}", AUDIT, {"audit_scope": "x"}, 404),
    edit("an audit of a foreign project", AUDITS + "/{audit_foreign}", AUDIT, {}, 404, who="stranger"),
    edit("an audit, at once", AUDIT_AT, AUDIT, {"audit_scope": "x"}, together=4),
    edit("an assignment", ASSIGN, PUNCH, None, leaves=changed(PUNCH)),
    edit("an assignment twice", ASSIGN, PUNCH, None, again=200, leaves=changed(PUNCH, 2)),
    edit("an assignment at once", ASSIGN, PUNCH, None, together=4, leaves=changed(PUNCH)),
    edit("an assignment of a closed item", PUNCHES + "/{shut_shared}/assign?assigned_to=" + UNKNOWN, PUNCH, None, 400),
    edit("an assignment to nobody", PUNCH_AT + "/assign?assigned_to=x", PUNCH, None, 422, by="python"),
    edit("an assignment, unknown", f"{PUNCHES}/{UNKNOWN}/assign?assigned_to={UNKNOWN}", PUNCH, None, 404),
    edit(
        "an assignment, foreign project",
        PUNCHES + "/{punch_foreign}/assign?assigned_to=" + UNKNOWN,
        PUNCH,
        None,
        404,
        who="stranger",
    ),
    edit(
        "a punch item",
        PUNCH_AT,
        PUNCH,
        {
            "title": " T ",
            "description": None,
            "room_ref": "r",
            "drawing_ref": None,
            "bim_element_ref": "b",
            "status": "in_progress",
            "severity": "critical",
            "assigned_to": UNKNOWN,
            "due_date": "2026-09-10T11:12:13.5Z",
            "photos_json": [{"b": 1, "a": "ü"}],
            "category": "finishes",
        },
    ),
    edit("a punch item, nothing", PUNCH_AT, PUNCH, {}),
    edit("a punch item, a move not allowed", PUNCH_AT, PUNCH, {"status": "closed"}, 400),
    edit("a closed punch item", PUNCHES + "/{shut_shared}", PUNCH, {"title": "x"}, 400),
    edit("a punch item, a null title", PUNCH_AT, PUNCH, {"title": None}, 0, by="python"),
    edit("a punch item, unknown", f"{PUNCHES}/{UNKNOWN}", PUNCH, {"title": "x"}, 404),
    edit("a punch item, foreign project", PUNCHES + "/{punch_foreign}", PUNCH, {}, 404, who="stranger"),
    edit("a punch item, at once", PUNCH_AT, PUNCH, {"title": "x"}, together=4),
    a_calibration("the least", {}),
    a_calibration(
        "every field",
        {
            "serial_number": " s ",
            "manufacturer": "m",
            "calibrated_by": "c",
            "certificate_url": " https://example.org/c ",
            "reference_standard": "r",
            "measurement_uncertainty": "u",
            "owner_user_id": UNKNOWN,
            "notes": "n",
        },
    ),
    a_calibration("an empty address", {"certificate_url": " "}, check=lambda body: body["certificate_url"] is None),
    a_calibration("another scheme", {"certificate_url": "javascript:x"}, 422, by="python"),
    a_calibration("dates the wrong way", {"valid_until": "2026-01-01"}, 400),
    a_calibration("a foreign project", {"project_id": "{foreign}"}, 404, who="stranger"),
    a_calibration("for the tenant", {"project_id": None}, by="python", leaves=None),
    a_calibration("sent at once", {}, together=4, leaves=made(CALIBRATION, 4)),
    edit(
        "a calibration",
        CAL_AT,
        CALIBRATION,
        {"instrument_name": "N", "serial_number": None, "status": "withdrawn", "certificate_url": ""},
    ),
    edit(
        "a calibration, its dates", CAL_AT, CALIBRATION, {"calibration_date": "2030-01-01", "valid_until": "2031-01-01"}
    ),
    edit("a calibration, nothing", CAL_AT, CALIBRATION, {}),
    edit("a calibration, dates the wrong way", CAL_AT, CALIBRATION, {"valid_until": "2000-01-01"}, 400),
    edit("a calibration of the tenant", CAL + "/{cal_none}", CALIBRATION, {"notes": "x"}, 0, by="python", leaves=None),
    edit("a calibration, unknown", f"{CAL}/{UNKNOWN}", CALIBRATION, {"notes": "x"}, 404),
    edit("a calibration, foreign project", CAL + "/{cal_foreign}", CALIBRATION, {}, 404, who="stranger"),
    edit("a calibration, at once", CAL_AT, CALIBRATION, {"notes": "x"}, together=4),
    delete("a calibration", CAL_AT, CALIBRATION),
    delete("a calibration, unknown", f"{CAL}/{UNKNOWN}", CALIBRATION, 404),
    delete("a calibration, foreign project", CAL + "/{cal_foreign}", CALIBRATION, 404, who="stranger"),
    delete("a calibration, twice", CAL_AT, CALIBRATION, again=404),
    delete("a calibration of the tenant", CAL + "/{cal_none}", CALIBRATION, 0, by="python", leaves=None),
]
CASES += WRITES

INSPECT_AT = ROOT + "inspections/{insp_shared}"
NCRS = ROOT + "ncrs/"
ACTIONS_OF = NCRS + "{ncr_shared}/actions"
VERIFY = ACTIONS_OF + "/{act_shared}/verify"
#: What scheduling and adding write.
SCHEDULED, ADDED = made(INSPECTION), made(ACTION)


def schedule(name: str, body: dict, expect: int = 201, **how) -> Case:  # noqa: ANN003
    base = {"project_id": "{shared}"}
    return create("an inspection", ROOT + "inspections", INSPECTION, base, name, body, expect, **how)


def step(name: str, body: dict, expect: int = 201, path: str = ACTIONS_OF, **how) -> Case:  # noqa: ANN003
    return create("an action", path, ACTION, {"description": "Neu"}, name, body, expect, **how)


def verify(name: str, path: str, expect: int = 200, **how) -> Case:  # noqa: ANN003
    if expect == 200 and how.keys().isdisjoint(("together", "leaves")):
        how["leaves"] = changed(ACTION)
    return write("POST", f"verified, {name}", path, expect, **how)


WRITES_OF_WORK = [
    schedule("the least", {}, check=lambda body: body["status"] == "scheduled" and body["photos_json"] == []),
    schedule(
        "every field",
        {
            "location_ref": " Achse ",
            "inspector_user_id": UNKNOWN,
            "scheduled_at": "2026-04-05T06:07:08Z",
            "bim_element_ref": "b",
            "drawing_ref": "d",
            "notes": "n",
            "photos_json": [{"z": 1, "a": "ü"}],
        },
    ),
    schedule("an unknown item", {"itp_item_id": UNKNOWN}, 404),
    schedule("an item of another project", {"project_id": "{own}", "itp_item_id": ITEMS[0]}, 404, who="lead"),
    schedule("a foreign project", {"project_id": "{foreign}"}, 404, who="stranger"),
    schedule("sent at once", {}, together=4, leaves=made(INSPECTION, 4)),
    edit(
        "an inspection",
        INSPECT_AT,
        INSPECTION,
        {
            "location_ref": None,
            "inspector_user_id": None,
            "scheduled_at": "2026-01-02T03:04:05Z",
            "performed_at": None,
            "status": "in_progress",
            "notes": " n ",
            "photos_json": [{"a": 1}],
        },
    ),
    edit("an inspection, nothing", INSPECT_AT, INSPECTION, {}),
    edit("an inspection passed by an edit", INSPECT_AT, INSPECTION, {"status": "passed"}, 400),
    edit("an inspection back", INSPECT_AT, INSPECTION, {"status": "scheduled"}, 400),
    edit("a passed inspection", ROOT + "inspections/{signed_shared}", INSPECTION, {"notes": "x"}, 400),
    edit("an inspection, unknown", ROOT + "inspections/" + UNKNOWN, INSPECTION, {"notes": "x"}, 404),
    edit("an inspection, foreign", ROOT + "inspections/{insp_foreign}", INSPECTION, {}, 404, who="stranger"),
    edit("an inspection, at once", INSPECT_AT, INSPECTION, {"notes": "x"}, together=4),
    step("the least", {}, leaves=ADDED),
    step(
        "every field",
        {"responsible_user_id": None, "due_date": "2026-09-01T00:00:00Z", "verification_method": " v "},
        leaves=ADDED,
    ),
    step(
        "the first of an open one", {}, path=NCRS + "{fresh_own}/actions", who="lead", leaves={**ADDED, **changed(NCR)}
    ),
    step("on a closed one", {}, 400, path=NCRS + "{over_shared}/actions"),
    step("unknown", {}, 404, path=NCRS + UNKNOWN + "/actions"),
    step("foreign project", {}, 404, path=NCRS + "{ncr_foreign}/actions", who="stranger"),
    step("sent at once", {}, together=4, leaves=made(ACTION, 4)),
    verify("one of two", VERIFY),
    verify(
        "the last one",
        NCRS + "{waiting_shared}/actions/{waiting_step_shared}/verify",
        leaves={**changed(ACTION), **changed(NCR)},
    ),
    verify("already", ACTIONS_OF + "/{acted_shared}/verify", 400),
    verify("on a closed one", NCRS + "{over_shared}/actions/{over_step_shared}/verify", 400),
    verify("an action of another one", ACTIONS_OF + "/{over_step_shared}/verify", 404),
    verify("unknown", ACTIONS_OF + "/" + UNKNOWN + "/verify", 404),
    verify("foreign project", NCRS + "{ncr_foreign}/actions/{act_foreign}/verify", 404, who="stranger"),
    verify("twice", VERIFY, again=400, leaves=changed(ACTION)),
    verify("at once", VERIFY, 0, together=4, statuses=(200, 400), leaves=changed(ACTION)),
]
CASES += WRITES_OF_WORK

PLANS_AT = ROOT + "itp-plans/"
NEW_ITEM_AT = PLANS_AT + PLAN_A + "/items"
GERMAN = {"Accept-Language": "de"}


def linked(method: str, name: str, path: str, body: dict, expect: int, leaves: dict | None = None, **how) -> Case:  # noqa: ANN003
    how.setdefault("who", "lead")
    return write(method, name, path, expect, body, leaves=leaves or {}, **how)


def item_cases() -> list[Case]:
    least = {"control_point_name": "n"}
    added = made(ITEM)

    def add(name: str, body: dict, expect: int = 201, path: str = NEW_ITEM_AT, **how) -> Case:  # noqa: ANN003
        how.setdefault("leaves", added if expect == 201 else {})
        return linked("POST", f"an item, {name}", path, {**least, **body}, expect, **how)

    return [
        add("the defaults", {}),
        add(
            "every field",
            {
                "sequence": 3,
                "criteria": " c ",
                "frequency": "f",
                "method": "m",
                "acceptance_criteria": "a",
                "hold_witness_point": "hold",
                "responsible_role": "inspector",
                "signatories_required": 2,
                "boq_position_id": POS_OWN,
                "csi_section_ref": "03",
                "spec_drawing_ref": "s",
                "bim_element_id": "b",
                "predecessor_itp_item_id": ITEM_A,
            },
        ),
        add("a position nobody has", {"boq_position_id": UNKNOWN}),
        add("a position of another project", {"boq_position_id": POS_AWAY}, 404),
        add("a predecessor of another plan", {"predecessor_itp_item_id": ITEM_SHUT}, 400),
        add("a predecessor nobody has, German", {"predecessor_itp_item_id": UNKNOWN}, 400, headers=GERMAN),
        add("a closed plan", {}, 400, path=PLANS_AT + PLAN_SHUT + "/items"),
        add("a sequence that is null", {"sequence": None}, 422, by="python"),
        add("eleven signatories", {"signatories_required": 11}, 422, by="python"),
        add("an unknown plan", {}, 404, path=PLANS_AT + UNKNOWN + "/items"),
        add("a foreign plan", {}, 404, path=PLANS_AT + PLAN_AWAY + "/items", who="stranger"),
        add("a viewer", {}, 403, who="viewer", by="python"),
        add("twice", {}, again=201, leaves=made(ITEM, 2)),
        add("at once", {}, together=4, leaves=made(ITEM, 4)),
    ]


def link_cases() -> list[Case]:
    def at(plan: str, item: str) -> str:
        return f"{PLANS_AT}{plan}/items/{item}/link-spec"

    c = at(PLAN_A, ITEM_C)
    moved = changed(ITEM)

    def link(name: str, body: dict, expect: int = 200, path: str = c, **how) -> Case:  # noqa: ANN003
        how.setdefault("leaves", moved if expect == 200 and body else {})
        return linked("PATCH", f"a link, {name}", path, body, expect, **how)

    return [
        link(
            "every field",
            {
                "boq_position_id": POS_OWN,
                "csi_section_ref": " 03 ",
                "spec_drawing_ref": "s",
                "bim_element_id": "b",
                "predecessor_itp_item_id": ITEM_A,
            },
        ),
        link("cleared", {"predecessor_itp_item_id": None, "boq_position_id": None}, path=at(PLAN_A, ITEM_B)),
        link("nothing", {}),
        link("a position of another project", {"boq_position_id": POS_AWAY}, 404),
        link("itself", {"predecessor_itp_item_id": ITEM_C}, 400),
        link("a predecessor of another plan", {"predecessor_itp_item_id": ITEM_SHUT}, 400),
        link("a circle, German", {"predecessor_itp_item_id": ITEM_B}, 400, path=at(PLAN_A, ITEM_A), headers=GERMAN),
        link("a closed plan", {"csi_section_ref": "x"}, 400, path=at(PLAN_SHUT, ITEM_SHUT)),
        link("an item of another plan", {}, 404, path=at(PLAN_A, ITEM_SHUT)),
        link("an unknown plan", {}, 404, path=at(UNKNOWN, ITEM_C)),
        link("a foreign plan", {}, 404, path=at(PLAN_AWAY, ITEM_C), who="stranger"),
        link("a viewer", {"csi_section_ref": "x"}, 403, who="viewer", by="python"),
        link("twice", {"csi_section_ref": "x"}, again=200, leaves=changed(ITEM, 2)),
        link("at once", {"csi_section_ref": "x"}, together=4),
    ]


def evidence_cases() -> list[Case]:
    path = ROOT + "inspections/{insp_own}/attach-evidence"
    least = {"document_id": DOC_OWN}
    attached = {**made(ATTACHMENT), **changed(INSPECTION), **made(TRAIL)}

    def attach(name: str, body: dict, expect: int = 201, at: str = path, **how) -> Case:  # noqa: ANN003
        how.setdefault("leaves", attached if expect == 201 else {})
        return linked("POST", f"evidence, {name}", at, body, expect, **how)

    return [
        attach("with attachment row, listed id and trail row", least),
        attach("every field", {**least, "caption": " Foto ü ", "file_hash_sha256": "AB" * 32}),
        attach("a document nobody has", {"document_id": UNKNOWN}),
        attach("a document of another project, German", {"document_id": DOC_AWAY}, 404, headers=GERMAN),
        attach("a short hash", {**least, "file_hash_sha256": "ab"}, 422, by="python"),
        attach("a hash that is none", {**least, "file_hash_sha256": "g" * 64}, 422, by="python"),
        attach("no document", {}, 422, by="python"),
        attach("an unknown inspection", least, 404, at=ROOT + "inspections/" + UNKNOWN + "/attach-evidence"),
        attach(
            "a foreign inspection", least, 404, at=ROOT + "inspections/{insp_foreign}/attach-evidence", who="stranger"
        ),
        attach("a viewer", least, 403, who="viewer", by="python"),
        attach("twice", least, again=400, leaves=attached),
    ]


def ncr_cases() -> list[Case]:
    one, fresh = NCRS + "{ncr_own}", NCRS + "{fresh_own}"
    moved = changed(NCR)
    trailed = {**changed(NCR), **made(TRAIL)}

    def edit_ncr(name: str, body: dict, expect: int = 200, path: str = one, **how) -> Case:  # noqa: ANN003
        how.setdefault("leaves", moved if expect == 200 and body else {})
        return linked("PATCH", f"an ncr, {name}", path, body, expect, **how)

    return [
        edit_ncr(
            "every field but the status",
            {
                "title": " T ",
                "description": "d",
                "severity": "critical",
                "root_cause": None,
                "cost_impact_currency": "CHF",
                "cost_impact_amount": "1234.567",
                "linked_inspection_id": "{insp_own}",
                "linked_variation_id": VAR_OWN,
            },
        ),
        edit_ncr(
            "links cleared", {"linked_inspection_id": None, "linked_variation_id": None, "cost_impact_amount": None}
        ),
        edit_ncr("nothing", {}),
        edit_ncr("the status it has", {"status": "open"}, path=fresh),
        edit_ncr("moved, with a trail row", {"status": "action_pending"}, path=fresh, leaves=trailed),
        edit_ncr("moved too far, German", {"status": "verifying"}, 400, path=fresh, headers=GERMAN),
        edit_ncr("closed by an edit", {"status": "closed"}, 400, path=fresh),
        edit_ncr("out of a state without moves", {"status": "open"}, 400),
        edit_ncr("a closed one", {"title": "x"}, 400, path=NCRS + "{over_own}"),
        edit_ncr("an inspection of another project", {"linked_inspection_id": "{insp_foreign}"}, 404),
        edit_ncr("an inspection nobody has", {"linked_inspection_id": UNKNOWN}, 404),
        edit_ncr("a variation of another project", {"linked_variation_id": VAR_AWAY}, 404),
        edit_ncr("a negative amount", {"cost_impact_amount": "-1"}, 422, by="python"),
        edit_ncr("an amount too large", {"cost_impact_amount": "1000000000000000"}, 422, by="python"),
        edit_ncr("an amount that rounds too large", {"cost_impact_amount": "999999999999999.995"}, 422, by="python"),
        edit_ncr("a null title", {"title": None}, 0, by="python"),
        edit_ncr("unknown", {"title": "x"}, 404, path=NCRS + UNKNOWN),
        edit_ncr("foreign", {"title": "x"}, 404, path=NCRS + "{ncr_foreign}", who="stranger"),
        edit_ncr("a viewer", {"title": "x"}, 403, who="viewer", by="python"),
        edit_ncr("twice", {"title": "x"}, again=200, leaves=changed(NCR, 2)),
        edit_ncr("at once", {"title": "x"}, together=4),
    ]


CASES += [*item_cases(), *link_cases(), *evidence_cases(), *ncr_cases()]

LOG, DELIVERY = "oe_activity_log", "oe_integrations_delivery"
#: A person who may do all this and works for the project "own".
LEAD = {"who": "lead"}


def heard(lines: int, events: int, times: int = 1) -> dict[str, int]:
    """The lines of the timeline and the deliveries of the webhook that the events of a change leave."""
    count = events * times
    log = made(LOG, lines * times) if lines else {}
    return {**log, **made(DELIVERY, count), **changed(DELIVERY, count)}


def at_once(lines: int, events: int, times: int = 1) -> dict[str, int]:
    """The same of several requests, where only the end counts."""
    log = made(LOG, lines * times) if lines else {}
    return {**log, **made(DELIVERY, events * times)}


def told(name: str, path: str, body: object = None, expect: int = 200, leaves: dict | None = None, **how) -> Case:  # noqa: ANN003
    return write("POST", name, path, expect, body, leaves=leaves or {}, **how)


def guarded(name: str, root: str, row: str, tail: str, body: object = None) -> list[Case]:
    """Who and what every change of one record refuses."""
    return [
        told(f"{name}, unknown", f"{root}{UNKNOWN}{tail}", body, 404),
        told(f"{name}, unknown, German", f"{root}{UNKNOWN}{tail}", body, 404, headers=GERMAN),
        told(f"{name}, foreign", f"{root}{{{row}_foreign}}{tail}", body, 404, who="stranger"),
        told(f"{name}, a viewer", f"{root}{{{row}_shared}}{tail}", body, 403, who="viewer", by="python"),
    ]


def plan_events() -> list[Case]:
    def activate(name: str, plan: str, expect: int = 200, **how) -> Case:  # noqa: ANN003
        return told(f"activate {name}", f"{PLANS_AT}{plan}/activate", None, expect, **how)

    def clone(name: str, body: dict, expect: int = 201, template: str = A_TEMPLATE, **how) -> Case:  # noqa: ANN003
        body = {"project_id": "{shared}", **body}
        return told(f"clone a template, {name}", f"{TEMPLATES}/{template}/clone", body, expect, **how)

    moved = {**changed(PLAN_TABLE), **heard(1, 1)}
    one = {**made(PLAN_TABLE), **made(ITEM), **heard(1, 1)}
    return [
        activate("a plan", "{plan_shared}", leaves=moved, check=lambda body: body["status"] == "active"),
        activate("a plan twice", "{plan_shared}", again=200, leaves={**changed(PLAN_TABLE, 2), **heard(1, 1, 2)}),
        activate("a plan at once", "{plan_shared}", together=4, leaves={**changed(PLAN_TABLE), **at_once(1, 1, 4)}),
        activate("a plan without items", "{bare_plan}", 400, **LEAD),
        activate("a superseded plan", "{old_plan}", 400, **LEAD),
        activate("a closed plan, German", PLAN_SHUT, 400, headers=GERMAN, **LEAD),
        *guarded("activate a plan", PLANS_AT, "plan", "/activate"),
        clone(
            "one item with its defaults",
            {},
            leaves=one,
            check=lambda body: (body["name"], body["version"], body["status"]) == ("Beton", 2, "draft"),
        ),
        clone(
            "a name and two full items",
            {"name_override": " Platte ", "wbs_ref": " 1.2 "},
            template="{full}",
            leaves={**made(PLAN_TABLE), **made(ITEM, 2), **heard(1, 1)},
            check=lambda body: (body["name"], body["wbs_ref"]) == ("Platte", "1.2"),
        ),
        clone("an empty name", {"name_override": " "}, leaves=one, check=lambda body: body["name"] == "Beton"),
        clone("a number written as text", {}, template="{odd}", leaves=one, by="python"),
        clone("inactive", {}, 400, template="{retired}"),
        clone("unknown", {}, 404, template=UNKNOWN),
        clone("too long a name", {"name_override": "x" * 256}, 422, by="python"),
        clone("a foreign project", {"project_id": "{foreign}"}, 404, who="stranger"),
        clone("a viewer", {}, 403, who="viewer", by="python"),
        clone("twice", {}, again=201, leaves={**made(PLAN_TABLE, 2), **made(ITEM, 2), **heard(1, 1, 2)}),
        clone("at once", {}, together=4, leaves={**made(PLAN_TABLE, 4), **made(ITEM, 4), **at_once(1, 1, 4)}),
    ]


def release_events() -> list[Case]:
    root, least = ROOT + "inspections/", {"justification": "geprüft"}
    freed = {**made(RELEASE), **made(TRAIL)}

    def release(name: str, body: dict, expect: int = 201, row: str = "{held_shared}", **how) -> Case:  # noqa: ANN003
        if expect == 201:
            how.setdefault("leaves", {**freed, **heard(1, 1)})
        return told(f"release, {name}", f"{root}{row}/release", body, expect, **how)

    return [
        release("a hold point, with a trail row", least),
        release(
            "a witness point, every field",
            {"justification": " ü ", "approval_route_id": UNKNOWN},
            row="{held_own}",
            check=lambda body: body["justification"] == "ü",
            **LEAD,
        ),
        release("released before", least, 409, row=INSPECTIONS[0]),
        release("released before, German", least, 409, row=INSPECTIONS[0], headers=GERMAN),
        release("without an item", least, 400, row="{insp_shared}"),
        release("of a review point", least, 400, row="{looked}", **LEAD),
        release("not passed", least, 400, row="{unpassed}", **LEAD),
        release("no reason", {"justification": " "}, 422, by="python"),
        *guarded("release", root, "held", "/release", least),
        release("twice", least, again=409, leaves={**freed, **heard(1, 1)}),
        # In Python the unique index refuses the later ones, also with 409.
        release("at once", least, 0, together=4, statuses=(201, 409), leaves={**freed, **at_once(1, 1)}),
    ]


def ncr_events() -> list[Case]:
    raised = {**made(NCR), **made(TRAIL)}

    def new(name: str, body: dict, expect: int = 201, events: tuple[int, int] = (2, 4), **how) -> Case:  # noqa: ANN003
        if expect == 201:
            how.setdefault("leaves", {**raised, **heard(*events)})
        body = {"project_id": "{shared}", "title": "Riss", "description": "Wand", **body}
        return told(f"raise an ncr, {name}", ROOT + "ncrs", body, expect, **how)

    def close(name: str, row: str, expect: int = 200, **how) -> Case:  # noqa: ANN003
        return told(f"close an ncr, {name}", f"{NCRS}{row}/close", None, expect, **how)

    closed = {**changed(NCR), **made(TRAIL)}
    priced = {"cost_impact_currency": "EUR"}
    return [
        new("the least, with a trail row", {}, check=lambda b: (b["severity"], b["status"]) == ("minor", "open")),
        new(
            "every field, critical",
            {
                "title": " T ",
                "severity": "critical",
                "root_cause": " r ",
                "cost_impact_amount": "1234.567",
                "linked_inspection_id": "{insp_shared}",
                **priced,
            },
            events=(3, 5),
            check=lambda body: body["cost_impact_amount"] == "1234.57",
        ),
        new("major", {"severity": "major"}),
        new("major and about safety", {"severity": "major", "title": "Safety rail"}, events=(3, 5)),
        new("a whole amount", {"cost_impact_amount": "5", **priced}, check=lambda b: b["cost_impact_amount"] == "5"),
        new("a number", {"cost_impact_amount": 7.5, **priced}, check=lambda b: b["cost_impact_amount"] == "7.5"),
        new("a zero without a currency", {"cost_impact_amount": "0.0"}),
        new("an amount without a currency", {"cost_impact_amount": "5"}, 400),
        new("an amount without a currency, German", {"cost_impact_amount": "5"}, 400, headers=GERMAN),
        new("a negative amount", {"cost_impact_amount": "-1", **priced}, 422, by="python"),
        new(
            "an amount that rounds too large", {"cost_impact_amount": "999999999999999.995", **priced}, 422, by="python"
        ),
        new("an inspection nobody has", {"linked_inspection_id": UNKNOWN}, 404),
        new("an inspection of another project", {"linked_inspection_id": "{insp_own}"}, 404),
        new("no such severity", {"severity": "x"}, 422, by="python"),
        new("a null currency", {"cost_impact_currency": None}, 422, by="python"),
        new("a foreign project", {"project_id": "{foreign}"}, 404, who="stranger"),
        new("a viewer", {}, 403, who="viewer", by="python"),
        new("twice", {}, again=201, leaves={**made(NCR, 2), **made(TRAIL, 2), **heard(2, 4, 2)}),
        new("at once", {}, together=4, leaves={**made(NCR, 4), **made(TRAIL, 4), **at_once(2, 4, 4)}),
        close("with a trail row", "{solved_shared}", leaves={**closed, **heard(1, 2)}),
        close("closed before", "{over_shared}", 400),
        close("closed before, German", "{over_shared}", 400, headers=GERMAN),
        close("cancelled", "{dropped}", 400, **LEAD),
        close("a step not verified", "{undone}", 400, **LEAD),
        close("no steps", "{stepless}", 400, **LEAD),
        close("too early", "{early}", 400, **LEAD),
        *guarded("close an ncr", NCRS, "solved", "/close"),
        close("twice", "{solved_shared}", again=400, leaves={**closed, **heard(1, 2)}),
        close(
            "at once",
            "{solved_shared}",
            0,
            together=4,
            statuses=(200, 400),
            python_repeats=True,
            leaves={**closed, **at_once(1, 2)},
        ),
    ]


def punch_events() -> list[Case]:
    def new(name: str, body: dict, expect: int = 201, **how) -> Case:  # noqa: ANN003
        if expect == 201:
            how.setdefault("leaves", {**made(PUNCH), **heard(1, 1)})
        return told(
            f"a new punch item, {name}", PUNCHES, {"project_id": "{shared}", "title": "Leiste", **body}, expect, **how
        )

    def close(name: str, row: str, expect: int = 200, **how) -> Case:  # noqa: ANN003
        return told(f"close a punch item, {name}", f"{PUNCHES}/{row}/close", None, expect, **how)

    closed = {**changed(PUNCH), **heard(1, 2)}
    return [
        new("the least", {}, check=lambda body: (body["status"], body["source"]) == ("open", "manual")),
        new(
            "every field",
            {
                "title": " T ",
                "description": " d ",
                "room_ref": "r",
                "drawing_ref": "z",
                "bim_element_ref": "b",
                "severity": "major",
                "assigned_to": UNKNOWN,
                "due_date": "2026-09-10T11:12:13.5Z",
                "photos_json": [{"b": 1, "a": "ü"}],
                "source": "walkthrough",
                "category": "structure",
            },
        ),
        new("no such source", {"source": "x"}, 422, by="python"),
        new("photos that are null", {"photos_json": None}, 422, by="python"),
        new("a foreign project", {"project_id": "{foreign}"}, 404, who="stranger"),
        new("a viewer", {}, 403, who="viewer", by="python"),
        new("twice", {}, again=201, leaves={**made(PUNCH, 2), **heard(1, 1, 2)}),
        new("at once", {}, together=4, leaves={**made(PUNCH, 4), **at_once(1, 1, 4)}),
        close("ready", "{fixed_shared}", leaves=closed, check=lambda body: body["closed_at"] is not None),
        close("closed before", "{shut_shared}", leaves=closed),
        close("assigned", "{punch_shared}", 400),
        close("assigned, German", "{punch_shared}", 400, headers=GERMAN),
        *guarded("close a punch item", PUNCHES + "/", "fixed", "/close"),
        close("twice", "{fixed_shared}", again=200, leaves={**changed(PUNCH, 2), **heard(1, 2, 2)}),
        close("at once", "{fixed_shared}", together=4, leaves={**changed(PUNCH), **at_once(1, 2, 4)}),
    ]


def audit_events() -> list[Case]:
    least = {"description": "Ordner fehlt"}

    def finding(name: str, body: dict, expect: int = 201, row: str = "{audit_shared}", **how) -> Case:  # noqa: ANN003
        if expect == 201:
            how.setdefault("leaves", {**made(FINDING), **heard(1, 1)})
        return told(f"a finding, {name}", f"{AUDITS}/{row}/findings", body, expect, **how)

    def complete(name: str, query: str = "", expect: int = 200, row: str = "{audit_shared}", **how) -> Case:  # noqa: ANN003
        if expect == 200:
            how.setdefault("leaves", {**changed(AUDIT), **heard(1, 2)})
        return told(f"complete an audit, {name}", f"{AUDITS}/{row}/complete{query}", None, expect, **how)

    def link(name: str, more: str = "", expect: int = 200, row: str = "{supplied_shared}", **how) -> Case:  # noqa: ANN003
        if expect == 200:
            how.setdefault("leaves", heard(0, 1))
        path = f"{AUDITS}/{row}/link-subcontractor?subcontractor_id={UNKNOWN}{more}"
        return told(f"link an audit, {name}", path, None, expect, **how)

    return [
        finding("the least", least, check=lambda b: (b["finding_type"], b["status"]) == ("observation", "open")),
        finding(
            "every field",
            {
                "finding_type": "critical",
                "description": " d ",
                "clause_ref": "8.7",
                "corrective_action_required": " c ",
                "due_date": "2026-09-10T11:12:13Z",
            },
        ),
        finding("of a closed audit", least, 400, row="{ended_shared}"),
        finding("of a closed audit, German", least, 400, row="{ended_shared}", headers=GERMAN),
        finding("no such type", {**least, "finding_type": "x"}, 422, by="python"),
        *guarded("a finding", AUDITS + "/", "audit", "/findings", least),
        finding("twice", least, again=201, leaves={**made(FINDING, 2), **heard(1, 1, 2)}),
        finding("at once", least, together=4, leaves={**made(FINDING, 4), **at_once(1, 1, 4)}),
        complete("no rating", check=lambda b: b["performed_at"] is not None and b["overall_rating"] is None),
        complete("its rating kept", row="{supplied_shared}", check=lambda body: body["overall_rating"] == 3),
        complete("rated", "?overall_rating=5", check=lambda body: body["overall_rating"] == 5),
        complete("rated too high", "?overall_rating=6", 422, by="python"),
        complete("closed before", "", 400, row="{ended_shared}"),
        complete("closed before, German", "", 400, row="{ended_shared}", headers=GERMAN),
        *guarded("complete an audit", AUDITS + "/", "audit", "/complete"),
        complete("twice", again=200, leaves={**changed(AUDIT, 2), **heard(1, 2, 2)}),
        complete("at once", together=4, leaves={**changed(AUDIT), **at_once(1, 2, 4)}),
        link("the default", check=lambda body: body["rating_delta"] == 0),
        link("a loss", "&rating_delta=-5", check=lambda body: body["rating_delta"] == -5),
        link("too much", "&rating_delta=6", 422, by="python"),
        link("no number", "&rating_delta=x", 422, by="python"),
        link("an internal audit", "", 400, row="{audit_shared}"),
        link("an internal audit, German", "", 400, row="{audit_shared}", headers=GERMAN),
        *guarded("link an audit", AUDITS + "/", "supplied", "/link-subcontractor?subcontractor_id=" + UNKNOWN),
        told("link an audit to nobody", AUDITS + "/{supplied_shared}/link-subcontractor", None, 422, by="python"),
        link("twice", again=200, leaves=heard(0, 1, 2)),
        link("at once", together=4, leaves=at_once(0, 1, 4)),
    ]


CASES += [*plan_events(), *release_events(), *ncr_events(), *punch_events(), *audit_events()]


# A new record answers the photos as they were sent, a changed one as the database keeps them.
PHOTOS = {"photos_json": [{"zz": 1, "a": "ü"}]}
CASES += [
    schedule("photos in the order sent", PHOTOS),
    edit("an inspection, photos in the order stored", INSPECT_AT, INSPECTION, PHOTOS),
    edit("a punch item, photos in the order stored", PUNCH_AT, PUNCH, PHOTOS),
    told(
        "a new punch item, photos in the order sent",
        PUNCHES,
        {"project_id": "{shared}", "title": "Leiste", **PHOTOS},
        201,
        leaves={**made(PUNCH), **heard(1, 1)},
    ),
    a_template("items in the order of the schema", {"items": [{"sequence": 1, "control_point_name": "a"}]}),
]
TREND = ROOT + "reports/fpy-trend?project_id={shared}"
CASES += [
    Case("trend of the yield", TREND, check=lambda body: len(body["buckets"]) == 12),
    Case("trend by the month", TREND + "&period_days=30&periods=24"),
    Case("trend of one kind of work", TREND + "&period_days=90&periods=4&work_type=w"),
    Case("trend of a kind without a plan", TREND + "&work_type=nothing", check=lambda body: body["buckets"] == []),
    Case("trend of too long a period", TREND + "&period_days=91", expect=422, by="python"),
    Case("trend of nothing", ROOT + "reports/fpy-trend?project_id={company}", who="lead"),
    Case("trend, an outsider", TREND, who="stranger", expect=404),
    Case("trend, no sign-in", TREND, who=None, expect=401),
]

RECORD_OF, DOSSIER_OF = ONE + "/compliance-export", ROOT + "itp-plans/{}/compliance-export"
MOMENTS = {DOSSIER_OF.format(plan): "generated_at" for plan in PLANS}
CASES += [
    *of_each("record", RECORD_OF, OF_PLACES),
    *of_each("dossier", DOSSIER_OF, [PLANS[at] for at in (0, 5, 10, 15)]),
    Case("record, three signatures", RECORD_OF.format(INSPECTIONS[0]), check=lambda b: len(b["signatures"]) == 3),
    Case("record without an item", RECORD_OF.format(INSPECTIONS[1]), check=lambda b: b["control_point_name"] is None),
    Case("dossier with records", DOSSIER_OF.format(PLANS[0]), check=lambda b: len(b["records"]) > 0),
    *(
        case
        for what, path in (
            ("record", RECORD_OF.format(INSPECTIONS[0])),
            ("record without an item", RECORD_OF.format(INSPECTIONS[1])),
            ("dossier", DOSSIER_OF.format(PLANS[0])),
        )
        for case in (
            Case(f"{what} as a sheet", path + "?format=csv"),
            Case(f"{what} as JSON, named", path + "?format=json"),
            Case(f"{what} in another format", path + "?format=xml", expect=422, by="python"),
            Case(f"{what} as a sheet, a foreign person", path + "?format=csv", who="stranger", expect=404),
        )
    ),
]


# -- management-review -----------------------------------------------------------------------------

REVIEW = ROOT + "reports/management-review"
NEW_REVIEW = {"project_id": "{shared}", "period_from": "2026-05-01", "period_to": "2026-05-31"}
BODY["POST " + REVIEW] = {**NEW_REVIEW, "project_id": "{project_id}"}
_before_review = seed


async def seed(world: World) -> None:  # noqa: F811
    """A bad March in the lead's own project: every threshold is passed, and both edges of the month are there."""
    await _before_review(world)
    own = world.projects["own"]
    first, last, after = "2026-03-01T00:00:00+00:00", "2026-03-31T23:59:59.999999+00:00", "2026-04-01T00:00:00+00:00"
    for at, when in enumerate((first, last, after, None)):
        audit = await world.fill(AUDIT, project_id=own, status="completed" if at else "closed", performed_at=when)
        for status, closed in (("open", None), ("action_pending", None), ("closed", when)):
            await world.fill(
                FINDING, audit_id=audit, status=status, closed_at=closed,
                created_at=datetime.fromisoformat(when or after),
            )  # fmt: skip
        await world.fill(
            NCR, project_id=own, status="closed" if at == 1 else "open", raised_at=when, cost_impact_amount=None,
            cost_impact_currency="",
        )  # fmt: skip
        for status in ("passed", "failed", "passed"):
            await world.fill(INSPECTION, project_id=own, itp_item_id=None, status=status, performed_at=when)
    await world.fill(
        NCR, project_id=own, status="open", raised_at=last, cost_impact_amount=7, cost_impact_currency="CHF"
    )
    for _ in range(51):
        await world.fill(PUNCH, project_id=own, status="open")
    await world.one_by_one(PLAN, INSPECTION, NCR, PUNCH, AUDIT)


def review(name: str, body: dict, expect: int = 200, **how) -> Case:  # noqa: ANN003
    return write("POST", "a review, " + name, REVIEW, expect, {**NEW_REVIEW, **body}, **how | {"leaves": {}})


MARCH = {"project_id": "{own}", "period_from": "2026-03-01", "period_to": "2026-03-31"}
CASES += [
    review("May", {}),
    review("May of another project", {"project_id": "{mine}"}, who="ann"),
    review("with a currency", {"project_id": "{mine}", "currency": " eur "}, who="ann"),
    review("an unknown currency", {"project_id": "{mine}", "currency": "XYZ"}, who="ann"),
    review(
        "a bad March",
        MARCH,
        who="lead",
        check=lambda b: (
            len(b["recommendations"]) == 4
            and (b["audits_completed"], b["findings_open"], b["findings_closed"]) == (2, 4, 2)
            and (b["ncrs_raised"], b["ncrs_closed"], b["inspections_total"]) == (3, 1, 6)
        ),
    ),
    review("one day", {**MARCH, "period_from": "2026-03-31"}, who="lead"),
    review(
        "nothing happened",
        {"period_from": "2020-01-01", "period_to": "2020-01-01"},
        check=lambda b: b["inspections_total"] == 0 and b["first_pass_yield"] == 0,
    ),
    review("backwards", {"period_to": "2026-04-30"}, 400),
    review("no such day", {"period_to": "2026-02-30"}, 422, by="python"),
    review("four letters", {"currency": "EURO"}, 422, by="python"),
    review("a stranger", {}, 404, who="stranger"),
    review("a role that is none", {}, 403, who="nobody"),
]
