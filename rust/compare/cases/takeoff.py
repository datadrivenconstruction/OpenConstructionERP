"""CAD sessions of two people, and the bill lines of a shared and a foreign project."""

from datetime import UTC, datetime, timedelta

from kit import Case, World

CAD = "oe_takeoff_cad_session"
BOQ, POSITION = "oe_boq_boq", "oe_boq_position"
TABLES = [CAD, POSITION, BOQ]
API = "/api/v1/takeoff"
SESSIONS = f"{API}/cad-data/sessions/"
LINES = f"{API}/scope/boq-lines/?project_id="
APART = "7c2e0000-0000-4000-8a77-000000000002"
#: The bills outside the project apart, taken away by their ids.
BILLS = {name: f"7c2e0000-0000-4000-8a77-0000000000{at}" for at, name in (("e1", "mine"), ("e2", "foreign"))}
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


def ids(world: World, project: str) -> str:
    return APART if project == "shared" else world.projects[project]


async def sessions(world: World) -> None:
    ahead = datetime.now(UTC) + timedelta(days=30)
    for minutes, name, who, project, permanent, expires in (
        (1, "kept", "ann", "shared", True, START),
        (2, "live", "ann", None, False, ahead),
        (3, "expired", "ann", None, False, START),
        (4, "bens", "ben", None, True, ahead),
        (5, "in-anns-project", "ben", "mine", False, ahead),
        (6, "foreign", "ben", "foreign", True, ahead),
    ):
        await world.fill(
            CAD,
            session_id=name,
            user_id=world.people[who],
            filename=f"{name}.rvt",
            file_format="rvt",
            display_name="Gebäude" if name == "kept" else ("" if name == "live" else None),
            element_count=minutes,
            extraction_time=1.5 * minutes,
            project_id=ids(world, project) if project else None,
            is_permanent=permanent,
            expires_at=expires,
            elements_data="[]",
            columns_metadata="{}",
            created_at=START + timedelta(minutes=minutes, microseconds=120 if minutes % 2 else 0),
        )


async def lines(world: World) -> None:
    for project, count in (("shared", 3), ("foreign", 1), ("mine", 55)):
        extra = {"id": BILLS[project]} if project in BILLS else {}
        bill = await world.fill(BOQ, **extra, project_id=ids(world, project), name="LV", metadata="{}")
        for n in range(count):
            heading = project == "shared" and n == 0
            await world.fill(
                POSITION,
                boq_id=bill,
                ordinal=f"01.{n:03}",
                description="Stahlbeton – Ärger 50%" if n == 1 else f"Zeile {n}",
                unit="section" if heading else "m3",
                quantity="0" if heading else "2.5",
                unit_rate="" if heading else "100",
                sort_order=n,
                classification="{}",
                cad_element_ids="[]",
                metadata="{}",
            )


async def seed(world: World) -> None:
    """Nothing: the rows are only there while these cases run."""


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    await sessions(world)
    await lines(world)


async def leave(world: World) -> None:
    await world.db.execute(f"DELETE FROM {CAD}")
    await world.clear_apart(APART, BOQ)
    for bill in BILLS.values():
        await world.db.execute(f"DELETE FROM {BOQ} WHERE id = $1", bill)


def names(*wanted: str):  # noqa: ANN201
    return lambda body: [row["session_id"] for row in body] == list(wanted)


def found(count: int, truncated: bool = False):  # noqa: ANN201
    return lambda body: len(body["items"]) == count and body["truncated"] is truncated


EMPTY = [Case("no sessions", SESSIONS, check=lambda body: body == [])]

CASES = [
    Case("sessions", SESSIONS, check=names("in-anns-project", "live", "kept")),
    Case("saved sessions", SESSIONS + "?saved_only=true", check=names("kept")),
    Case("sessions of an administrator", SESSIONS, who="admin", check=lambda body: len(body) == 5),
    Case("sessions of a project", SESSIONS + "?project_id={shared}", check=names("kept")),
    Case("sessions of another person", SESSIONS, who="stranger", check=names()),
    Case("sessions of a foreign project", SESSIONS + "?project_id={foreign}", expect=404),
    Case("sessions, no such id", SESSIONS + "?project_id=x", expect=400, by="python"),
    Case("sessions, no sign-in", SESSIONS, who=None, expect=401),
    Case("sessions, a role without the permission", SESSIONS, who="nobody", expect=403),
    Case("bill lines", LINES + "{shared}", check=found(2)),
    Case("bill lines, searched", LINES + "{shared}&q=%C3%A4rger", check=found(1)),
    Case("bill lines, a percent sign", LINES + "{shared}&q=50%25", check=found(1)),
    Case("bill lines by number", LINES + "{shared}&q=%2001.002%20", check=found(1)),
    Case("bill lines, many", LINES + "{mine}", check=found(50, True)),
    Case("bill lines, a foreign project", LINES + "{foreign}", expect=404),
    Case("bill lines, an outsider", LINES + "{shared}", who="stranger", expect=404),
    Case("bill lines, no project", f"{API}/scope/boq-lines/", expect=422, by="python"),
    Case("bill lines, no sign-in", LINES + "{shared}", who=None, expect=401),
    Case("bill lines, a role without the permission", LINES + "{shared}", who="nobody", expect=403),
]
