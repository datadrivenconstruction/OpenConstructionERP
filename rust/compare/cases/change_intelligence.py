"""Open and ended change records of every kind, of a shared and a foreign project."""

from datetime import UTC, datetime, timedelta

from kit import Case, World

ORDER, NOTICE, REQUEST = "oe_changeorders_order", "oe_variations_notice", "oe_variations_request"
AGREED, MOC = "oe_variations_order", "oe_moc_entry"
TABLES = [ORDER, AGREED, REQUEST, NOTICE, MOC]
API = "/api/v1/change-intelligence/projects/"
BOARD, PLAN = "/cycle-time", "/coordination"
IMPACT, DIGEST, PROFILES = "/impact", "/comms-digest", "/intake/profiles"
LETTER = "oe_correspondence_correspondence"
MOMENTS = {API + name + BOARD: "as_of" for name in ("{shared}", "{own}", "{company}", "{foreign}", "{archived}")}
MOMENTS |= {name.replace(BOARD, DIGEST): "generated_at" for name in list(MOMENTS)}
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
    Case("agreed impact", API + "{shared}" + IMPACT, check=total(2, "approved_count")),
    Case("agreed impact, a foreign project", API + "{foreign}" + IMPACT, expect=404),
    Case("agreed impact, an outsider", API + "{shared}" + IMPACT, who="stranger", expect=404),
    Case("agreed impact, no permission", API + "{shared}" + IMPACT, who="nobody", expect=403),
    Case("threads", API + "{shared}" + DIGEST, check=total(3, "thread_count")),
    Case("threads, a foreign project", API + "{foreign}" + DIGEST, expect=404),
    Case("threads, an outsider", API + "{shared}" + DIGEST, who="stranger", expect=404),
    Case("threads, no permission", API + "{shared}" + DIGEST, who="nobody", expect=403),
    Case("intake profiles", API + "{shared}" + PROFILES, check=lambda body: len(body["profiles"]) == 2),
    Case("intake profiles, an outsider", API + "{shared}" + PROFILES, who="stranger", expect=404),
    Case("intake profiles, no permission", API + "{shared}" + PROFILES, who="nobody", expect=403),
]
