"""Warranties after handover with their defects, and what runs out, is late or may be released."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_dlp_defect", "oe_dlp_warranty"]
SHARED = "/api/v1/defects-liability/projects/{shared}/"
FOREIGN = "/api/v1/defects-liability/projects/{foreign}/"
MINE = "/api/v1/defects-liability/projects/{mine}/"
NOBODY = "00000000-0000-4000-8000-000000000000"
LARGE = [MINE + "warranties", MINE + "defects", MINE + "register?as_of=2026-06-01"]


def at(minute: int) -> dict[str, datetime]:
    made = datetime(2026, 1, 5, 8, 0, 0, 120 if minute % 2 else 0, tzinfo=UTC) + timedelta(minutes=minute)
    return {"created_at": made, "updated_at": made}


async def seed(world: World) -> None:
    ann = world.people["ann"]
    count = 0

    async def warranty(project: str, minute: int, **values: Any) -> str:
        fields = {
            "reference": f"W-{minute}",
            "title": f"Gewähr {minute}",
            "status": "in_dlp",
            "sort_order": 0,
            **at(minute),
            **values,
        }
        return await world.add("oe_dlp_warranty", project_id=world.projects[project], **fields)

    async def defect(project: str, of: str, **values: Any) -> str:
        nonlocal count
        count += 1
        fields = {"reference": f"D-{count}", "description": "Leck", "status": "open", **at(count), **values}
        return await world.add("oe_dlp_defect", project_id=world.projects[project], warranty_id=of, **fields)

    roof = await warranty(
        "shared",
        3,
        title="Dach",
        element_description="Abdichtung\n„Nord“",
        subcontractor_id=NOBODY,
        subcontractor_name=" Dach AG ",
        work_package="WP-1",
        warranty_type="workmanship",
        handover_date=date(2024, 2, 29),
        warranty_start_date=date(2023, 8, 31),
        warranty_months=60,
        warranty_end_date=date(2028, 8, 31),
        limitation_regime="de_bgb",
        dlp_end_date=date(2026, 5, 31),
        contract_id=NOBODY,
        document_id=NOBODY,
        notes="",
        created_by=ann,
    )
    pump = await warranty(
        "shared",
        1,
        status="expired",
        sort_order=1,
        subcontractor_name="Äther",
        warranty_type="manufacturer",
        handover_date=date(2024, 2, 29),
        limitation_regime="fr_civil_1792_6",
        dlp_end_date=date(2026, 6, 1),
        retention_release_date=date(2026, 6, 2),
    )
    await warranty("shared", 2, sort_order=1, subcontractor_name="Dach AG", dlp_end_date=date(2026, 7, 1))
    await warranty(
        "shared", 4, status="closed", subcontractor_name="  ", warranty_type="other", dlp_end_date=date(2025, 1, 1)
    )
    await warranty("shared", 5, status="on_hold", subcontractor_name="unassigned", limitation_regime="de_vob_b")
    await warranty(
        "shared", 6, status="odd", warranty_type="odd", limitation_regime="odd", handover_date=date(2024, 1, 1)
    )
    world.objects["defect_id_shared"] = await defect(
        "shared",
        roof,
        severity="major",
        raised_date=date(2026, 4, 1),
        due_date=date(2026, 5, 31),
        responsible_party="Dach AG",
        punchlist_id="p-1",
        ncr_id="n-1",
        photos='[{"photo_id": "a", "evidence": {"accuracy": 4.50, "at": null}}]',
        geo_lat=53.0,
        geo_lon=-0.25,
        created_by=ann,
    )
    await defect("shared", roof, status="rectifying", due_date=date(2026, 6, 1))
    await defect("shared", roof, status="rejected", due_date=date(2020, 1, 1), severity="minor")
    await defect("shared", roof, status="rectifying", due_date=date(2026, 5, 1))
    await defect("shared", pump, status="rectified", rectified_date=date(2026, 4, 30), severity="critical")
    kept = {"shared": roof}
    photo = '[{"photo_id": "a"}]'
    for project in ("own", "company", "archived", "foreign", "mine"):
        kept[project] = await warranty(project, 1, reference="W-kept", dlp_end_date=date(2026, 5, 1))
        world.objects[f"defect_id_{project}"] = await defect(project, kept[project], photos=photo)
    for number in range(min(world.scale, 5000)):
        many = await warranty(
            "mine",
            number,
            subcontractor_name=f"Firma {number % 12}",
            limitation_regime="fr_civil_1792",
            handover_date=date(2025, 1, 31),
            dlp_end_date=date(2026, 5, 1) + timedelta(days=number % 90),
        )
        await defect("mine", many, status="open" if number % 3 else "closed", due_date=date(2026, 5, 20))
    world.objects |= {f"warranty_id_{project}": row for project, row in kept.items()}
    world.objects |= {f"index_{project}": "0" for project in kept}
    world.objects["index_unknown"] = "0"


AS_OF = "register?as_of=2026-06-01"
EMPTY = [
    Case("no warranties", SHARED + "warranties", check=lambda body: body == []),
    Case("an empty register", SHARED + "register", check=lambda body: body["overall_health_score"] is None),
    Case("nothing to release", SHARED + "retention-release-readiness", check=lambda body: body["ready_count"] == 0),
]
CASES = [
    Case("warranties", SHARED + "warranties", check=lambda body: len(body) == 6 and body[-1]["reference"] == "W-2"),
    Case("warranties on hold", SHARED + "warranties?status=on_hold", check=lambda body: len(body) == 1),
    Case(
        "warranties by all filters",
        SHARED + "warranties?status=in_dlp&warranty_type=workmanship&work_package=WP-1&subcontractor_id=" + NOBODY,
        check=lambda body: len(body) == 1,
    ),
    Case("warranties of an empty package", SHARED + "warranties?work_package=", check=lambda body: body == []),
    Case("warranties of an unknown status", SHARED + "warranties?status=lost", expect=422, by="python"),
    Case("warranties of no subcontractor", SHARED + "warranties?subcontractor_id=x", expect=422, by="python"),
    Case("warranties, stranger", SHARED + "warranties?status=lost", who="stranger", expect=404),
    Case(
        "one warranty",
        SHARED + "warranties/{warranty_id_shared}",
        check=lambda body: body["limitation_end_date"] == "2028-08-31" and body["limitation_months"] == 60,
    ),
    Case("a warranty of another project", SHARED + "warranties/{warranty_id_own}", expect=404, by="python"),
    Case("no warranty", SHARED + "warranties/" + NOBODY, expect=404, by="python"),
    Case("defects", SHARED + "defects", check=lambda body: len(body) == 5),
    Case(
        "defects of a warranty", SHARED + "defects?warranty_id={warranty_id_shared}", check=lambda body: len(body) == 4
    ),
    Case("serious open defects", SHARED + "defects?status=open&severity=major", check=lambda body: len(body) == 1),
    Case("defects of an unknown severity", SHARED + "defects?severity=odd", expect=422, by="python"),
    Case("defects of a warranty elsewhere", SHARED + "defects?warranty_id={warranty_id_own}", expect=404, by="python"),
    Case("defects, stranger", SHARED + "defects", who="stranger", expect=404),
    Case(
        "register on a day",
        SHARED + AS_OF,
        unordered=True,
        check=lambda body: (
            body["overall_health_score"] == "83.33"
            and len(body["expiring"]) == 2
            and len(body["overdue_defects"]) == 2
            and body["subcontractors"][-1]["total"] == 3
        ),
    ),
    Case("register today", SHARED + "register", unordered=True),
    Case(
        "register, no horizon",
        SHARED + AS_OF + "&horizon_days=0",
        unordered=True,
        check=lambda body: len(body["expiring"]) == 1,
    ),
    Case("register, too far", SHARED + AS_OF + "&horizon_days=3651", expect=422, by="python"),
    Case("register on no day", SHARED + "register?as_of=2026-02-30", expect=422, by="python"),
    Case("register on a short day", SHARED + "register?as_of=20260601", by="python"),
    Case("register of a foreign project", FOREIGN + "register", expect=404),
    Case(
        "what may be released",
        SHARED + "retention-release-readiness?as_of=2026-06-01",
        check=lambda body: body["ready_count"] == 2,
    ),
    Case("what may be released today", SHARED + "retention-release-readiness"),
    Case("what may be released, stranger", SHARED + "retention-release-readiness", who="stranger", expect=404),
]

# ── Writes ──

ROOT = "/api/v1/defects-liability/projects/{project_id}/"
NEW_WARRANTY = ROOT + "warranties"
WARRANTY = ROOT + "warranties/{warranty_id}"
NEW_DEFECT = WARRANTY + "/defects"
DEFECT = ROOT + "defects/{defect_id}"
PHOTO = DEFECT + "/photos/{index}"

BODY = {
    "POST " + NEW_WARRANTY: {"reference": "W-new", "title": "New"},
    "PATCH " + WARRANTY: {"title": "Renamed"},
    "POST " + NEW_DEFECT: {"reference": "D-new", "description": "Crack"},
    "PATCH " + DEFECT: {"description": "Changed"},
}


def write(method: str, name: str, path: str, expect: int, rows: dict[str, int], body: Any = None, **how: Any) -> Case:
    """A write that leaves `rows`, and nothing when it is refused."""
    how.setdefault("who", "manager")
    how.setdefault("leaves", rows if expect < 300 else {})
    return Case(name, path, method=method, expect=expect, body=body, **how)


ADD = SHARED + "warranties"
ONE = SHARED + "warranties/{warranty_id_shared}"
ADD_DEFECT = ONE + "/defects"
FAULT = SHARED + "defects/{defect_id_shared}"
W_NEW, W_SET, D_NEW, D_SET = (
    {"INSERT oe_dlp_warranty": 1},
    {"UPDATE oe_dlp_warranty": 1},
    {"INSERT oe_dlp_defect": 1},
    {"UPDATE oe_dlp_defect": 1},
)
FULL = {
    "reference": "  W-99 ",
    "title": "Fassade",
    "element_description": "Nord\n«Ü»",
    "subcontractor_id": NOBODY,
    "subcontractor_name": "Bau",
    "work_package": "WP-2",
    "warranty_type": "extended",
    "handover_date": "2025-08-31",
    "limitation_regime": "de_vob_b",
    "dlp_end_date": "2027-01-01",
    "status": "expiring",
    "contract_id": NOBODY,
    "sort_order": 4,
    "notes": None,
}

WRITES = [
    write("POST", "warranty: the period from its regime", ADD, 201, W_NEW, FULL),
    write("POST", "warranty: a typed end stays", ADD, 201, W_NEW, {**FULL, "warranty_end_date": "2030-01-01"}),
    write("POST", "warranty: months sent as null stay", ADD, 201, W_NEW, {**FULL, "warranty_months": None}),
    write("POST", "warranty: nothing to count from", ADD, 201, W_NEW, {**FULL, "handover_date": None}),
    write("POST", "warranty: the plainest", ADD, 201, W_NEW, {"reference": "W-new", "title": "New"}),
    write("POST", "warranty: a taken reference", ADD, 409, {}, {"reference": "W-3", "title": "x"}),
    write("POST", "warranty: no title", ADD, 422, {}, {"reference": "W-new"}, by="python"),
    write("POST", "warranty: an unknown regime", ADD, 422, {}, {**FULL, "limitation_regime": "odd"}, by="python"),
    write("POST", "warranty: stranger", ADD, 404, {}, {"reference": "W-new", "title": "x"}, who="stranger"),
    write("PATCH", "warranty: every field", ONE, 200, W_SET, {**FULL, "warranty_end_date": None}),
    write("PATCH", "warranty: a regime derives anew", ONE, 200, W_SET, {"limitation_regime": "fr_civil_1792"}),
    write("PATCH", "warranty: what it holds already", ONE, 200, {}, {"title": "Dach", "warranty_months": 60}),
    write("PATCH", "warranty: a taken reference", ONE, 409, {}, {"reference": "W-1"}),
    write("PATCH", "warranty: a title that is null", ONE, 0, {}, {"title": None}, by="python"),
    write("PATCH", "warranty: of another project", SHARED + "warranties/{warranty_id_own}", 404, {}, {"title": "x"}),
    write("DELETE", "warranty: with its defects", ONE, 204, {"DELETE oe_dlp_warranty": 1, "DELETE oe_dlp_defect": 4}),
    write("DELETE", "warranty: unknown", SHARED + "warranties/" + NOBODY, 404, {}),
    write(
        "POST",
        "defect: every field",
        ADD_DEFECT,
        201,
        D_NEW,
        {
            "reference": "D-99",
            "description": " Riss ",
            "severity": "critical",
            "raised_date": "2026-06-01",
            "due_date": None,
            "status": "rectifying",
            "responsible_party": "",
            "punchlist_id": "p-2",
            "geo_lat": 48.5,
            "geo_lon": -12,
        },
    ),
    write(
        "POST",
        "defect: under a warranty elsewhere",
        SHARED + "warranties/{warranty_id_own}/defects",
        404,
        {},
        {"reference": "D-99", "description": "x"},
    ),
    write("PATCH", "defect: fields", FAULT, 200, D_SET, {"status": "closed", "severity": None, "geo_lat": 1.5}),
    write("PATCH", "defect: what it holds already", FAULT, 200, {}, {"geo_lat": 53.0, "due_date": "2026-05-31"}),
    write("PATCH", "defect: a status that is null", FAULT, 0, {}, {"status": None}, by="python"),
    write("PATCH", "defect: of another project", SHARED + "defects/{defect_id_own}", 404, {}, {"status": "closed"}),
    write("DELETE", "photo: removed", FAULT + "/photos/0", 200, D_SET),
    write("DELETE", "photo: past the end", FAULT + "/photos/1", 422, {}),
    write("DELETE", "photo: before the start", FAULT + "/photos/-1", 422, {}),
    write("DELETE", "photo: of another project", SHARED + "defects/{defect_id_own}/photos/0", 404, {}),
    write("DELETE", "photo: stranger", FAULT + "/photos/0", 404, {}, who="stranger"),
]
CASES += WRITES
