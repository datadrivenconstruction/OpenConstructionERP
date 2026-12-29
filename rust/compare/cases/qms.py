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
TABLES = [ACTION, NCR, PUNCH, AUDIT, SIGNATURE, *ROWS]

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


async def seed(world: World) -> None:
    await put(world, ROWS)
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
    Case("calibrations of a project", CAL + "?project_id={shared}", check=size(4)),
    Case("calibrations by state", CAL + "?project_id={shared}&status=expired", check=size(0)),
    Case("calibrations, a page", CAL + "?project_id={shared}&limit=2&offset=1", check=size(2)),
    Case("calibrations of a foreign project", CAL + "?project_id={foreign}", who="stranger", expect=404),
    Case("calibrations, a role that is none", CAL + "?project_id={shared}", who="nobody", expect=403),
    Case("calibrations without a project", CAL, expect=400, by="python"),
    Case("calibration of the company", f"{CAL}/{CALIBRATIONS[0]}"),
    Case("calibration of no project, by a stranger", f"{CAL}/{CALIBRATIONS[1]}", who="stranger"),
    Case("calibration of a project, by a stranger", f"{CAL}/{CALIBRATIONS[0]}", who="stranger", expect=404),
    Case(
        "yield", ROOT + "reports/first-pass-yield?project_id={shared}", check=lambda b: b["first_pass_yield"] == 0.3333
    ),
    Case("yield of nothing", ROOT + "reports/first-pass-yield?project_id={company}", who="lead"),
]

EMPTY = [
    Case(f"no {what}", f"{ROOT}{what}?project_id={{shared}}", check=size(0))
    for what in ("inspections", "ncrs", "punch-items", "audits", "itp-plans", "calibrations")
] + [Case("no templates", ROOT + "itp-templates", check=size(0))]
