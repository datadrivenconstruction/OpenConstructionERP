"""Open and ended change records of every kind, of a shared and a foreign project."""

import json
from datetime import UTC, date, datetime, timedelta

from kit import Case, World

ORDER, NOTICE, REQUEST = "oe_changeorders_order", "oe_variations_notice", "oe_variations_request"
AGREED, MOC = "oe_variations_order", "oe_moc_entry"
MEETING, RISK = "oe_meetings_meeting", "oe_risk_register"
RFI, SUBMITTAL = "oe_rfi_rfi", "oe_submittals_submittal"
CLAIM, CONTRACT = "oe_variations_eot_claim", "oe_contracts_contract"
TABLES = [ORDER, AGREED, REQUEST, NOTICE, MOC, MEETING, RISK, RFI, SUBMITTAL, CLAIM, CONTRACT]
API = "/api/v1/change-intelligence/projects/"
BOARD, PLAN, OWED = "/cycle-time", "/coordination", "/commitments"
CLOCKS = "/notice-register"
IMPACT, DIGEST, PROFILES = "/impact", "/comms-digest", "/intake/profiles"
LETTER = "oe_correspondence_correspondence"
MOMENTS = {API + name + BOARD: "as_of" for name in ("{shared}", "{own}", "{company}", "{foreign}", "{archived}")}
MOMENTS |= {name.replace(BOARD, other): "generated_at" for name in list(MOMENTS) for other in (DIGEST, OWED, CLOCKS)}
APART = "7c2e0000-0000-4000-8a77-000000000001"
#: The one row outside the project apart, taken away by its id.
ELSEWHERE = "7c2e0000-0000-4000-8a77-0000000000f1"


async def seed(world: World) -> None:
    """Nothing: the rows are only there while these cases run."""


async def leave(world: World) -> None:
    await world.clear_apart(APART, *TABLES, LETTER)
    await world.db.execute(
        f"DELETE FROM {LETTER} WHERE project_id = $1 AND reference_number = 'COR-4'", world.projects["foreign"]
    )
    await world.db.execute(f"DELETE FROM {ORDER} WHERE id = $1", ELSEWHERE)


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    today = datetime.now(UTC).date()
    rows = (
        (ORDER, "shared", "CO-1", "submitted", "ben", -5, "  Zusatzdecke "),
        (ORDER, "shared", "CO-2", "Executed ", "ben", -5, "ended"),
        (NOTICE, "shared", "VN-1", "draft", "", 1, "Behinderung – Ärger"),
        (REQUEST, "shared", "VR-1", "submitted", None, 30, "far"),
        (AGREED, "shared", "VO-1", "issued", "ann", None, "no date"),
        (MOC, "shared", "M-1", "open", "ben", 2, "soon"),
        (MOC, "shared", "M-2", "closed", "ben", 2, "ended"),
        (ORDER, "foreign", "X-1", "submitted", "ben", -1, "foreign"),
        (ORDER, "shared", "CO-3", "approved", "ben", None, "agreed"),
    )
    for number, (table, project, code, status, party, due, title) in enumerate(rows):
        created = datetime.now(UTC) - timedelta(days=40 - number * 3, hours=7)
        await world.fill(
            table,
            **({"id": ELSEWHERE} if project == "foreign" else {}),
            project_id=APART if project == "shared" else world.projects[project],
            code=code,
            title=title,
            status=status,
            ball_in_court=world.people.get(party, party) if party is not None else None,
            response_due_date=None if due is None else (today + timedelta(days=due)).isoformat(),
            created_at=created,
            updated_at=created + timedelta(days=1),
        )
    for number, (project, subject, direction, sent, received, meta) in enumerate(
        (
            ("shared", "Schalung", "incoming", "2026-05-01", None, "{}"),
            ("shared", "RE: fwd:  Schalung ", "outgoing", "2026-05-03", None, "{}"),
            ("shared", "Aufmaß", "incoming", None, "2026-05-02", '{"requires_reply": false}'),
            ("shared", "Ohne Datum", "outgoing", None, None, "{}"),
            ("foreign", "Fremd", "incoming", "2026-05-09", None, "{}"),
        )
    ):
        await world.fill(
            LETTER,
            project_id=APART if project == "shared" else world.projects[project],
            reference_number=f"COR-{number}",
            subject=subject,
            direction=direction,
            date_sent=sent,
            date_received=received,
            linked_rfi_id=None,
            metadata=meta,
        )
    # Agreed money: one order, its mirror (left out), one of another currency.
    order = await world.db.fetchval(f"SELECT id FROM {AGREED} WHERE project_id = $1", APART)
    await world.db.execute(f"UPDATE {AGREED} SET final_cost_impact = 1200.50, currency = 'EUR' WHERE id = $1", order)
    await world.db.execute(f"UPDATE {ORDER} SET cost_impact = -2000, currency = 'CHF' WHERE code = 'CO-3'")
    await world.db.execute(
        f"UPDATE {ORDER} SET metadata = json_build_object('variation_order_id', $1::text) WHERE code = 'CO-2'",
        str(order),
    )
    await owed(world, today)
    await clocks(world, today)


async def clocks(world: World, today: date) -> None:
    """A contract form and, per record, the days its clocks are counted from."""

    def on(days: int, clock: str = "") -> str:
        return (today + timedelta(days=days)).isoformat() + clock

    for status, terms in (("draft", '{"standard": "JCT 2016"}'), ("active", '{"family": "NEC4 ECC Option A"}')):
        await world.fill(CONTRACT, project_id=APART, code=f"C-{status}", status=status, terms=terms)
    for table, code, values in (
        (ORDER, "CO-1", {"submitted_at": on(-30, "T08:15:00+02:00")}),
        (ORDER, "CO-2", {"submitted_at": on(-9), "approved_at": on(-2)}),
        (ORDER, "CO-3", {"contractor_submission_date": on(-9)}),
        (NOTICE, "VN-1", {"raised_at": on(-1), "target_response_date": on(3), "title": ""}),
        (
            REQUEST,
            "VR-1",
            {
                "requested_at": on(-80),
                "submitted_at": on(-5, "T10:00:00Z"),
                "contract_standard": "CCDC 2",
                "contract_clause_ref": " GC 6.6.1 ",
            },
        ),
    ):
        names = ", ".join(f"{name} = ${n}" for n, name in enumerate(values, 2))
        await world.db.execute(
            f"UPDATE {table} SET {names} WHERE code = $1 AND project_id = '{APART}'",  # noqa: S608
            code,
            *values.values(),
        )
    for status, begins, raised in (("draft", on(-70), on(-3)), ("granted", on(-20), on(-15)), ("draft", None, None)):
        await world.fill(
            CLAIM, project_id=APART, status=status, claim_period_start=begins, raised_at=raised, description=""
        )
    await world.fill(
        LETTER,
        project_id=APART,
        reference_number="COR-9",
        subject="Notice of claim vr-1, VR-10",
        direction="incoming",
        correspondence_type="letter",
        linked_document_ids="[]",
        metadata='{"requires_reply": false}',
    )


async def owed(world: World, today: date) -> None:
    """What meetings, risks, questions and submittals still ask for, late, soon and without a day."""

    def on(days: int) -> str:
        return (today + timedelta(days=days)).isoformat()

    created = datetime.now(UTC) - timedelta(days=11, hours=5)
    row = {"project_id": APART, "created_at": created, "updated_at": created}
    actions = [
        {"description": " Gerüst prüfen ", "owner_id": "ben", "due_date": on(-3), "status": "open"},
        "no action",
        {"title": "counted second", "owner": 7, "due": on(4) + "T09:30:00+02:00", "status": ""},
        {"description": "done", "owner_id": "ben", "status": " Completed "},
        {"action": "nobody's", "description": None, "due_date": "next week"},
    ]
    await world.fill(MEETING, **row, meeting_number="MTG-1", status="draft", action_items=json.dumps(actions))
    measures = [
        {"description": "Abdichten", "responsible_id": "ann", "due_date": on(-3), "status": "in_progress"},
        {"description": "over", "responsible_id": "ann", "status": "resolved"},
    ]
    await world.fill(RISK, **row, code="R-1", mitigation_actions=json.dumps(measures))
    ann, ben = world.people["ann"], world.people["ben"]
    for number, (status, ball, assigned, answer_by, needed) in enumerate(
        (
            ("open", None, ben, None, on(-9)),
            ("answered", ann, ben, on(6), on(-9)),
            ("closed", ann, None, on(-20), None),
        )
    ):
        await world.fill(
            RFI,
            **row,
            rfi_number=f"RFI-{number}",
            subject=f" Frage {number}",
            status=status,
            ball_in_court=ball,
            assigned_to=assigned,
            response_due_date=answer_by,
            date_required=needed,
        )
    for number, (status, ball, reviewer, needed) in enumerate(
        (("submitted", None, ann, on(-1)), ("revise_and_resubmit", ben, ann, None), ("approved", ben, ann, on(-1)))
    ):
        await world.fill(
            SUBMITTAL,
            **row,
            submittal_number=f"SUB-{number}",
            title=f"Muster {number}",
            status=status,
            ball_in_court=ball,
            reviewer_id=reviewer,
            date_required=needed,
        )


def total(count: int, key: str = "total_open"):  # noqa: ANN201
    return lambda body: body[key] == count


EMPTY = [Case("an empty plan", API + "{shared}" + PLAN, check=total(0, "total"))]

CASES = [
    Case("waiting on whom", API + "{shared}" + BOARD, check=total(6)),
    Case("waiting on whom, a foreign project", API + "{foreign}" + BOARD, expect=404),
    Case("waiting on whom, an outsider", API + "{shared}" + BOARD, who="stranger", expect=404),
    Case("waiting on whom, no sign-in", API + "{shared}" + BOARD, who=None, expect=401),
    Case("waiting on whom, no permission", API + "{shared}" + BOARD, who="nobody", expect=403),
    Case("what first", API + "{shared}" + PLAN, check=total(6, "total")),
    Case("what first, a foreign project", API + "{foreign}" + PLAN, expect=404),
    Case("what first, an outsider", API + "{shared}" + PLAN, who="stranger", expect=404),
    Case("what first, no sign-in", API + "{shared}" + PLAN, who=None, expect=401),
    Case("what first, no permission", API + "{shared}" + PLAN, who="nobody", expect=403),
    # Two change orders, three actions of a meeting, one of a risk, two questions, two submittals.
    Case("what is owed", API + "{shared}" + OWED, check=total(10)),
    Case("what is owed, a foreign project", API + "{foreign}" + OWED, expect=404),
    Case("what is owed, an outsider", API + "{shared}" + OWED, who="stranger", expect=404),
    Case("what is owed, no sign-in", API + "{shared}" + OWED, who=None, expect=401),
    Case("what is owed, no permission", API + "{shared}" + OWED, who="nobody", expect=403),
    Case(
        "clocks",
        API + "{shared}" + CLOCKS,
        check=lambda body: body["contract_standard"] == "NEC" and body["summary"]["total"] >= 7,
    ),
    Case("clocks of another form", API + "{shared}" + CLOCKS + "?standard=ccdc&due_soon_days=30"),
    Case("clocks of no known form", API + "{shared}" + CLOCKS + "?standard=own&due_soon_days=0"),
    Case("clocks, a window that is none", API + "{shared}" + CLOCKS + "?due_soon_days=x", expect=422, by="python"),
    Case("clocks, a foreign project", API + "{foreign}" + CLOCKS, expect=404),
    Case("clocks, an outsider", API + "{shared}" + CLOCKS, who="stranger", expect=404),
    Case("clocks, no sign-in", API + "{shared}" + CLOCKS, who=None, expect=401),
    Case("clocks, no permission", API + "{shared}" + CLOCKS, who="nobody", expect=403),
    Case("agreed impact", API + "{shared}" + IMPACT, check=total(2, "approved_count")),
    Case("agreed impact, a foreign project", API + "{foreign}" + IMPACT, expect=404),
    Case("agreed impact, an outsider", API + "{shared}" + IMPACT, who="stranger", expect=404),
    Case("agreed impact, no permission", API + "{shared}" + IMPACT, who="nobody", expect=403),
    Case("threads", API + "{shared}" + DIGEST, check=total(4, "thread_count")),
    Case("threads, a foreign project", API + "{foreign}" + DIGEST, expect=404),
    Case("threads, an outsider", API + "{shared}" + DIGEST, who="stranger", expect=404),
    Case("threads, no permission", API + "{shared}" + DIGEST, who="nobody", expect=403),
    Case("intake profiles", API + "{shared}" + PROFILES, check=lambda body: len(body["profiles"]) == 2),
    Case("intake profiles, an outsider", API + "{shared}" + PROFILES, who="stranger", expect=404),
    Case("intake profiles, no permission", API + "{shared}" + PROFILES, who="nobody", expect=403),
]
