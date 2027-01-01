"""Surfaces and volumes: the surfaces, the history of a calculation, the summary and the bill search."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from kit import UNKNOWN, Case, Reader, World

TABLES = ["oe_survey_volume_event", "oe_survey_volume", "oe_survey_surface"]
API = "/api/v1/surfaces-volumes/"
OF = API + "projects/{mine}/"
HISTORY = API + "volumes/{volume_id}/history"
MESH = API + "surfaces/{surface_id}/mesh"
ONE = API + "volumes/{volume_id}"
BASE = {
    HISTORY: API + "projects/{shared}/surfaces",
    MESH: API + "projects/{shared}/surfaces",
    "GET " + ONE: API + "volumes/{sv_team_volume}",
    "DELETE " + ONE: API + "volumes/{sv_team_draft}",
    "POST " + ONE + "/confirm": API + "volumes/{sv_team_draft}/confirm",
}
#: An editor may compute a volume and still not confirm it.
READERS = {"POST " + ONE + "/confirm": Reader(("manager", "superuser"))}
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


def at(minutes: int, microsecond: int = 0) -> datetime:
    return START + timedelta(minutes=minutes, microseconds=microsecond)


async def seed(world: World) -> None:
    project, ann = world.projects["mine"], world.people["ann"]
    surfaces = []
    for code, values in (
        (
            "SV-S2",
            {
                "vertices": json.dumps([[0, 0, 1], [10.5, 0.0, 1.25], [0, 10, 463101.123456]]),
                "faces": json.dumps([[0, 1, 2]]),
                "breaklines": json.dumps([[[0, 0, 0], [1, 1, 1]]]),
                "area_m2": D("1234.567"),
                "epsg": 25832,
            },
        ),
        (
            "SV-S1",
            {
                "z_min": D("-1.2500"),
                "z_max": D("101.5"),
                "note": "Baugrube Süd",
                "accuracy_tier": "fine",
            },
        ),
        (
            "SV-S3",
            {
                "breaklines": "null",
                "source": "landxml",
                "source_filename": "Gelände.xml",
                "point_count": 9,
            },
        ),
        ("SV-S1", {"z_min": D("-1.2500"), "z_max": D("101.5"), "note": "Baugrube Süd", "accuracy_tier": "fine"}),
        ("SV-S3", {"breaklines": "null", "source": "landxml", "source_filename": "Gelände.xml", "point_count": 9}),
        ("SV-S4", {"vertices": json.dumps([[0, 0, 0.00001]]), "faces": "[]"}),
    ):
        surfaces.append(
            await world.add(
                "oe_survey_surface",
                project_id=project,
                code=code,
                name=code,
                **{"vertices": "[]", "faces": "[]", **values},
            )
        )
    volumes = []
    for code, status, cut, fill, area, covered, pct, tier, reason in (
        ("SV-V1", "confirmed", "100.105", "0.1", "200", "150.5", "75.25", "coarse", ""),
        (
            "SV-V2",
            "sent",
            "0.2",
            "33.333",
            "10.005",
            "10.005",
            "100",
            "LOA10",
            "Sichtprüfung",
        ),
        ("SV-V3", "draft", "7", "3", "50", "0.2", "0.4", None, ""),
        ("SV-V4", "draft", "12.345", "1", "100", "80", "80", None, ""),
    ):
        volumes.append(
            await world.add(
                "oe_survey_volume",
                project_id=project,
                code=code,
                name=code,
                status=status,
                base_surface_id=surfaces[0],
                compare_surface_id=surfaces[1] if code != "SV-V3" else surfaces[0],
                cut_m3=D(cut),
                fill_m3=D(fill),
                calc_area_m2=D(area),
                covered_area_m2=D(covered),
                coverage_pct=D(pct),
                accuracy_tier=tier,
                override_reason=reason,
            )
        )
    for minute, action, quantity, details in (
        (2, "confirmed", D("100.105"), {"acknowledged": ["VOL-004"]}),
        (1, "computed", None, {"cell_size_m": 0.5, "method": "grid", "boundary": None}),
    ):
        await world.add(
            "oe_survey_volume_event",
            project_id=project,
            volume_id=volumes[0],
            action=action,
            quantity=quantity,
            details=json.dumps(details),
            user_id=ann if quantity else None,
            user_name="Änn" if quantity else "",
            created_at=at(minute, 1000 * minute),
        )
    bill = await world.add(
        "oe_boq_boq",
        project_id=project,
        name="Erdarbeiten",
        description="",
        status="draft",
        is_locked=False,
        metadata="{}",
    )
    for order, unit, description in (
        (2, "m3", "Aushub Baugrube"),
        (1, "M³", "Verfüllung"),
        (3, "m2", "Planum"),
    ):
        await world.add(
            "oe_boq_position",
            boq_id=bill,
            ordinal=f"0{order}",
            description=description,
            unit=unit,
            quantity="12.50",
            unit_rate="10",
            total="125",
            classification="{}",
            source="manual",
            cad_element_ids="[]",
            validation_status="pending",
            metadata="{}",
            sort_order=order,
            version=1,
        )
    await world.add(
        "oe_survey_volume_event",
        project_id=project,
        volume_id=volumes[3],
        action="computed",
        details="{}",
        user_name="",
    )
    world.objects.update(sv_volume=volumes[0], sv_bare=volumes[1], sv_bad=volumes[2], sv_draft=volumes[3])
    world.objects.update(sv_mesh=surfaces[0], sv_tiny=surfaces[5], sv_empty=surfaces[1])


def of_project(path: str, *queries: str) -> list[Case]:
    def case(label: str, url: str, expect: int = 200, **how) -> Case:
        return Case(f"{path}, {label}", url, expect=expect, **how)

    return [
        # First, so that the role cases run in a project with the whole team.
        case("nothing there", API + "projects/{shared}/" + path),
        case("normal", OF + path),
        case("unknown project", API + f"projects/{UNKNOWN}/" + path, 404),
        case("no id", API + "projects/nothing/" + path, 0, by="python"),
        *[case(query, OF + path + query) for query in queries],
    ]


def history(label: str, volume: str, query: str = "", expect: int = 200, **how) -> Case:
    return Case(
        f"history, {label}",
        HISTORY.replace("{volume_id}", volume) + query,
        expect=expect,
        **how,
    )


def mesh(label: str, surface: str, expect: int = 200, **how) -> Case:
    return Case(f"mesh, {label}", MESH.replace("{surface_id}", surface), expect=expect, **how)


PAGES = ("?limit=1&offset=1", "?offset=99")
EMPTY = [Case("no surfaces", OF + "surfaces"), Case("no figures", OF + "summary")]
CASES = [
    *of_project("surfaces", *PAGES),
    *of_project("summary"),
    *of_project(
        "boq-positions",
        *PAGES,
        "?q=aus",
        "?q=%20verf%20",
        "?unit=",
        "?unit=m2",
        "?unit=M3&q=0",
    ),
    Case(
        "boq-positions, long unit",
        OF + "boq-positions?unit=abcdefghijk",
        expect=422,
        by="python",
    ),
    Case("surfaces, limit zero", OF + "surfaces?limit=0", expect=422, by="python"),
    history("normal", "{sv_volume}"),
    history("page", "{sv_volume}", "?limit=1&offset=1"),
    history("none", "{sv_bare}"),
    history("someone else", "{sv_volume}", expect=404, who="stranger"),
    history("unknown", UNKNOWN, expect=404, by="python"),
    history("no id", "nothing", expect=0, by="python"),
    mesh("normal", "{sv_mesh}", check=lambda body: len(body["vertices"]) == 3 and body["faces"] == [[0, 1, 2]]),
    mesh("nothing in it", "{sv_empty}", check=lambda body: body["vertices"] == [] and body["z_min"] == -1.25),
    mesh("a height with an exponent", "{sv_tiny}", by="python"),
    mesh("someone else", "{sv_mesh}", expect=404, who="stranger"),
    mesh("no sign-in", "{sv_mesh}", expect=401, who=None),
    mesh("unknown", UNKNOWN, expect=404, by="python"),
    mesh("no id", "nothing", expect=0, by="python"),
]


async def arrive(world: World) -> None:
    """A surface that only the delete removes, and volumes the whole team may open."""
    shared = world.projects["shared"]
    world.objects["gone"] = await world.fill("oe_survey_surface", project_id=shared)
    for name in ("volume", "draft", "bad"):
        row = await world.db.fetchrow("SELECT * FROM oe_survey_volume WHERE id = $1", world.objects[f"sv_{name}"])
        fresh = {"id": str(uuid.uuid4()), "project_id": shared}
        world.objects[f"sv_team_{name}"] = await world.add("oe_survey_volume", **dict(row) | fresh)


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_survey_surface WHERE id = $1", world.objects["gone"])
    for name in ("volume", "draft", "bad"):
        await world.db.execute("DELETE FROM oe_survey_volume WHERE id = $1", world.objects[f"sv_team_{name}"])


CASES += [
    Case(
        "delete",
        "/api/v1/surfaces-volumes/surfaces/{gone}",
        method="DELETE",
        expect=204,
        leaves={"DELETE oe_survey_surface": 1},
    ),
    Case("delete twice", "/api/v1/surfaces-volumes/surfaces/{gone}", method="DELETE", expect=204, again=404),
    Case(
        "delete, an outsider",
        "/api/v1/surfaces-volumes/surfaces/{gone}",
        who="stranger",
        method="DELETE",
        expect=404,
        leaves={},
    ),
    Case(
        "delete an unknown one",
        "/api/v1/surfaces-volumes/surfaces/7c2e0000-0000-4000-8041-000000000001",
        method="DELETE",
        expect=404,
        by="python",
    ),
]


# Removing a calculation.
def removed(name: str, volume: str, expect: int = 204, **how) -> Case:  # noqa: ANN003
    path = f"/api/v1/surfaces-volumes/volumes/{volume}"
    rows = {"DELETE oe_survey_volume": 1, "DELETE oe_survey_volume_event": 1} if expect == 204 else {}
    how = {"leaves": rows} | ({} if expect == 204 else {"by": "python"}) | how
    return Case(name, path, method="DELETE", expect=expect, **how)


CASES += [
    removed("remove a draft calculation", "{sv_draft}"),
    removed("remove a draft calculation twice", "{sv_draft}", again=404),
    removed("remove a confirmed calculation", "{sv_volume}", 409),
    removed("remove a calculation, someone else", "{sv_draft}", 404, who="stranger", by="rust"),
    removed("remove a calculation, viewer", "{sv_draft}", 403, who="viewer"),
    removed("remove an unknown calculation", UNKNOWN, 404),
]
VOLUMES = API + "volumes/"
DRAFT = VOLUMES + "{sv_draft}"
ACK = {"acknowledge": ["VOL-002"]}


def confirm(name: str, volume: str, body, expect: int = 200, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(
        name,
        VOLUMES + volume + "/confirm",
        method="POST",
        body=body,
        expect=expect,
        **{"who": "manager", **how},
    )


CASES += [
    Case("volumes", OF + "volumes"),
    Case("volumes, a page in German", OF + "volumes?limit=2&offset=1&locale=de"),
    Case("a volume", VOLUMES + "{sv_volume}"),
    Case("a draft volume, in French", DRAFT + "?locale=fr"),
    Case("a volume, an outsider", DRAFT, expect=404, who="stranger"),
    Case("a volume that is not", VOLUMES + UNKNOWN, expect=404, by="python"),
    confirm(
        "confirm",
        "{sv_team_draft}",
        ACK,
        leaves={
            "INSERT oe_survey_volume_event": 1,
            "INSERT oe_core_audit_log": 1,
            "INSERT oe_activity_log": 1,
            "UPDATE oe_survey_volume": 2,
        },
    ),
    confirm("confirm twice", "{sv_team_draft}", ACK, again=409),
    confirm("confirm without acknowledging", "{sv_team_draft}", {}, 409, leaves={}),
    confirm("confirm a result with an error", "{sv_team_bad}", ACK, 409, leaves={}),
    confirm("confirm what is confirmed", "{sv_team_volume}", ACK, 409, leaves={}),
    confirm("confirm, an editor", "{sv_team_draft}", ACK, 403, who="ann", by="python", leaves={}),
    confirm("confirm, a viewer", "{sv_team_draft}", ACK, 403, who="viewer", by="python"),
    confirm("confirm, an outsider", "{sv_team_draft}", ACK, 404, who="stranger", leaves={}),
]
