"""Soft locks: those the caller holds, who holds an entity, taking, keeping and releasing one."""

from datetime import UTC, datetime, timedelta

from kit import Case, Reader, World

TABLES = ["oe_collab_lock"]
MINE = "/api/v1/collaboration-locks/my/"


async def seed(world: World) -> None:
    now = datetime.now(UTC)
    for who, kind, project, ends in (
        ("ann", "boq_position", "own", 3600),
        ("ann", "document", "shared", 7200),
        ("ann", "task", "own", -60),
        ("ben", "document", "company", 3600),
        ("ann", "project", "mine", 3600),
    ):
        world.objects[f"lock_{who}_{kind}"] = await world.add(
            "oe_collab_lock",
            entity_type=kind,
            entity_id=world.projects[project],
            user_id=world.people[who],
            locked_at=now - timedelta(hours=1),
            heartbeat_at=now.replace(microsecond=0),
            expires_at=now + timedelta(seconds=ends),
        )


async def in_the_middle_of_a_second(world: World) -> None:
    """Both sides are asked within half a second, so they count the same whole seconds."""
    await world.db.execute(
        "UPDATE oe_collab_lock SET expires_at = now() + interval '1000.5 seconds' WHERE expires_at > now()"
    )


_NAME: list[str | None] = []


async def without_a_name(world: World) -> None:
    await in_the_middle_of_a_second(world)
    _NAME[:] = [await world.db.fetchval("SELECT full_name FROM oe_users_user WHERE id = $1", world.people["ben"])]
    await world.db.execute("UPDATE oe_users_user SET full_name = $1 WHERE id = $2", " \u3000", world.people["ben"])


async def named_again(world: World) -> None:
    for name in _NAME:
        await world.db.execute("UPDATE oe_users_user SET full_name = $1 WHERE id = $2", name, world.people["ben"])


#: The two requests of a general case may be in two seconds.
ENTITY = "/api/v1/collaboration-locks/entity/"
COUNTDOWNS = dict.fromkeys((MINE, ENTITY), "remaining_seconds")

EMPTY: list[Case] = [Case("no locks", MINE, check=lambda body: body == [])]
CASES = [
    Case(
        "own locks that have not ended",
        MINE,
        before=in_the_middle_of_a_second,
        check=lambda body: [row["remaining_seconds"] for row in body] == [1000] * 3,
    ),
    Case(
        "a user without a name",
        MINE,
        who="ben",
        before=without_a_name,
        check=lambda body: len(body) == 1 and "@" in body[0]["user_name"],
    ),
    Case("locks of somebody without any", MINE, who="viewer", before=named_again, check=lambda body: body == []),
]


# Releasing. The route answers a bare 204, also for a lock that is gone.
ONE = "/api/v1/collaboration-locks/{lock_ann_document}/"
NOBODY = "00000000-0000-4000-8000-000000000000"
TAKE = "/api/v1/collaboration-locks/"
KEEP = "/api/v1/collaboration-locks/{lock_ann_project}/heartbeat/"
GONE, HELD = "DELETE /api/v1/collaboration-locks/{lock_id}/", "POST /api/v1/collaboration-locks/{lock_id}/heartbeat/"
#: Nobody holds these, so everybody who may open the project can ask and take.
RECORDS = {ENTITY: f"{ENTITY}?entity_type=project&entity_id={{project_id}}", f"POST {TAKE}": TAKE}
BODY = {f"POST {TAKE}": {"entity_type": "project", "entity_id": "{project_id}"}, HELD: {"extend_seconds": 30}}
SET_LATER = {f"POST {TAKE}": timedelta(seconds=60), HELD: timedelta(seconds=30)}
BASE = {GONE: ONE, HELD: KEEP}
READERS = {
    GONE: Reader(("ann",), refused=403, admin=False, by="rust"),
    HELD: Reader(("ann",), refused=404, admin=False, by="rust"),
}


def release(name: str, path: str, expect: int = 204, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", {})
    return Case(name, path, method="DELETE", expect=expect, **how)


# The delivery of the event is compared without a count.
CASES += [
    release("released", ONE, leaves=None),
    release("released twice", ONE, again=204, leaves=None),
    release("released at once", ONE, together=3, python_repeats=True, leaves={"DELETE oe_collab_lock": 1}),
    release("an ended lock released", "/api/v1/collaboration-locks/{lock_ann_task}/", leaves=None),
    release("a lock of somebody else", "/api/v1/collaboration-locks/{lock_ben_document}/", 403),
    release(
        "a lock of somebody else, German",
        "/api/v1/collaboration-locks/{lock_ben_document}/",
        403,
        headers={"Accept-Language": "de"},
    ),
    release("an unknown lock", f"/api/v1/collaboration-locks/{NOBODY}/"),
    release("released without a token", ONE, 401, who=None),
]


#: One record of every kind that can be locked, in a project of ann: kind, table and its parent.
PLACED = (
    ("boq", "oe_boq_boq", ""),
    ("boq_position", "oe_boq_position", "boq_id"),
    ("bim_model", "oe_bim_model", ""),
    ("bim_element", "oe_bim_element", "model_id"),
    ("change_order", "oe_changeorders_order", ""),
    ("document", "oe_documents_document", ""),
    ("inspection", "oe_inspections_inspection", ""),
    ("meeting", "oe_meetings_meeting", ""),
    ("ncr", "oe_ncr_ncr", ""),
    ("punchlist_item", "oe_punchlist_item", ""),
    ("requirement_set", "oe_requirements_set", ""),
    ("requirement", "oe_requirements_item", "requirement_set_id"),
    ("rfi", "oe_rfi_rfi", ""),
    ("risk", "oe_risk_register", ""),
    ("schedule", "oe_schedule_schedule", ""),
    ("schedule_activity", "oe_schedule_activity", "schedule_id"),
    ("submittal", "oe_submittals_submittal", ""),
    ("takeoff_document", "oe_takeoff_document", ""),
    ("task", "oe_tasks_task", ""),
    ("tender_package", "oe_tendering_package", ""),
    ("transmittal", "oe_transmittals_transmittal", ""),
)


async def arrive(world: World) -> None:
    above = ""
    for kind, table, parent in PLACED:
        place = {parent: above} if parent else {"project_id": world.projects["mine"]}
        if kind == "takeoff_document":
            place["owner_id"] = world.people["ann"]
        above = world.objects[f"at_{kind}"] = await world.fill(table, **place)


async def leave(world: World) -> None:
    for kind, table, _ in reversed(PLACED):
        await world.db.execute(f"DELETE FROM {table} WHERE id = $1", world.objects[f"at_{kind}"])


def asked(kind: str, entity: str) -> str:
    return f"{ENTITY}?entity_type={kind}&entity_id={entity}"


def ends(seconds: float):  # noqa: ANN201
    """The lock of ann on her own project ends so many seconds from now. Python removes ended locks for good."""

    async def before(world: World) -> None:
        await world.db.execute("DELETE FROM oe_collab_lock WHERE id = $1", world.objects["lock_ann_project"])
        now = datetime.now(UTC)
        await world.add(
            "oe_collab_lock",
            id=world.objects["lock_ann_project"],
            entity_type="project",
            entity_id=world.projects["mine"],
            user_id=world.people["ann"],
            locked_at=now - timedelta(hours=1),
            heartbeat_at=now - timedelta(minutes=30),
            expires_at=now + timedelta(seconds=seconds),
        )

    return before


GERMAN = {"Accept-Language": "de"}
CASES += [
    Case(
        "who holds it",
        asked("project", "{mine}"),
        before=ends(1000.5),
        check=lambda body: body["entity_type"] == "project" and body["remaining_seconds"] in (999, 1000),
    ),
    Case("who holds it, asked by an administrator", asked("project", "{mine}"), "admin", check=bool),
    Case("a lock that has ended", asked("project", "{mine}"), before=ends(-5), check=lambda body: body is None),
    Case("nobody holds it", asked("project", "{shared}"), before=ends(3600), check=lambda body: body is None),
    Case("another kind under the same id", asked("boq", "{mine}"), expect=404),
    Case("a kind nobody knows", asked("site", "{shared}"), expect=400),
    Case("a kind nobody knows, German", asked("site", "{shared}"), expect=400, headers=GERMAN),
    Case("a kind nobody knows and no id", asked("site", "x"), expect=400, by="python"),
    Case("an entity that is no id", asked("task", "x"), expect=400, by="python"),
    Case("a kind that is empty", asked("", "{shared}"), expect=422, by="python"),
    Case("no kind", f"{ENTITY}?entity_id={{shared}}", expect=422, by="python"),
    Case("no entity", f"{ENTITY}?entity_type=task", expect=422, by="python"),
    Case("an entity that is not on file", asked("task", NOBODY), expect=404),
    Case("an entity that is not on file, German", asked("task", NOBODY), expect=404, headers=GERMAN),
]
for kind, _, _ in PLACED:
    if kind != "requirement_set":
        CASES += [
            Case(f"nobody holds a {kind}", asked(kind, f"{{at_{kind}}}"), check=lambda body: body is None),
            Case(f"a {kind} of somebody else", asked(kind, f"{{at_{kind}}}"), "stranger", expect=404),
        ]
CASES += [
    Case("nobody holds a section", asked("boq_section", "{at_boq_position}"), check=lambda body: body is None),
    Case("a drawing asked for as a document", asked("document", "{at_takeoff_document}"), check=lambda b: b is None),
    Case("a document asked for as a drawing", asked("takeoff_document", "{at_document}"), check=lambda b: b is None),
]


def take(name: str, kind: str, entity: str, expect: int = 201, **how) -> Case:  # noqa: ANN003
    body = {"entity_type": kind, "entity_id": entity} | how.pop("more", {})
    how.setdefault("leaves", {"INSERT oe_collab_lock": 1} if expect == 201 else {})
    return Case(name, TAKE, method="POST", body=body, expect=expect, **how)


def keep(name: str, lock: str = "{lock_ann_project}", expect: int = 200, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", {"UPDATE oe_collab_lock": 1} if expect == 200 else {})
    how.setdefault("body", {"extend_seconds": 90})
    how.setdefault("later", timedelta(seconds=90))
    return Case(name, f"/api/v1/collaboration-locks/{lock}/heartbeat/", method="POST", expect=expect, **how)


#: The seconds that are left differ between the two requests.
TAKEN = {"expect": 409, "random": r'"remaining_seconds":\d+'}
CASES += [
    take("taken", "task", "{at_task}", check=lambda body: body["remaining_seconds"] == 60),
    take("taken for ten minutes", "ncr", "{at_ncr}", more={"ttl_seconds": 600}, later=timedelta(seconds=600)),
    take("a section taken", "boq_section", "{at_boq_position}", more={"ttl_seconds": 10}, later=timedelta(seconds=10)),
    take("taken and taken again", "rfi", "{at_rfi}", again=201, leaves=None),
    take("taken at once", "risk", "{at_risk}", together=4, leaves=None),
    take("taken again by its holder", "project", "{mine}", before=ends(500), leaves={"UPDATE oe_collab_lock": 1}),
    take("held by somebody else", "project", "{mine}", who="admin", before=ends(1000), **TAKEN),
    take("held by somebody else, German", "project", "{mine}", who="admin", headers=GERMAN, **TAKEN),
    take("an ended lock of its holder", "project", "{mine}", before=ends(-5), leaves={"UPDATE oe_collab_lock": 1}),
    take(
        "an ended lock of somebody else",
        "project",
        "{mine}",
        who="admin",
        before=ends(-5),
        leaves={"DELETE oe_collab_lock": 1, "INSERT oe_collab_lock": 1},
    ),
    take("a kind nobody knows, taken", "site", "{at_task}", 400, before=ends(3600)),
    take("taken, not on file", "task", NOBODY, 404),
    take("taken, not on file, German", "task", NOBODY, 404, headers=GERMAN),
    take("taken by a stranger", "task", "{at_task}", 404, who="stranger"),
    take("too short", "task", "{at_task}", 422, more={"ttl_seconds": 9}, by="python"),
    take("too long", "task", "{at_task}", 422, more={"ttl_seconds": 601}, by="python"),
    take("without an end", "task", "{at_task}", 422, more={"ttl_seconds": None}, by="python"),
    take("an id that is none, taken", "task", "x", 422, by="python"),
    keep("kept for longer", before=ends(20), check=lambda body: body["remaining_seconds"] == 90),
    keep("kept as long as usual", body={}, later=timedelta(seconds=30)),
    keep("kept shorter than before", body={"extend_seconds": 5}, before=ends(3000), later=timedelta(seconds=5)),
    keep("kept by somebody else", expect=404, who="admin"),
    keep("kept by a stranger", expect=404, who="stranger"),
    keep("kept after its end", expect=404, before=ends(-5)),
    keep("kept on an entity that is gone", "{lock_ann_boq_position}", 404, before=ends(3600)),
    keep("kept without a lock", NOBODY, 404),
    keep("kept without a lock, German", NOBODY, 404, headers=GERMAN),
    keep("kept too shortly", expect=422, body={"extend_seconds": 4}, by="python"),
    keep("kept under no id", "x", 422, by="python"),
]
