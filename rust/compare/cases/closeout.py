"""Close-out: the checklist of a package, its dossier settings and the delivery targets of a project."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import UNKNOWN, Case, World

from app.core.storage import resolve_data_dir

TABLES = [
    "oe_closeout_package",
    "oe_closeout_slot",
    "oe_closeout_binding",
    "oe_documents_document",
    "oe_integrations_webhook",
    "oe_integrations_config",
]
API = "/api/v1/closeout/"
CONFIG = API + "packages/{package_id}/dossier/config"
BASE = {CONFIG: API + "projects/{shared}/dossier-targets"}
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


async def package(world: World, project: str, dossier: object) -> str:
    return await world.add(
        "oe_closeout_package",
        project_id=world.projects[project],
        status="draft",
        completeness_pct=0,
        title="Übergabe",
        checklist_template="default",
        metadata=json.dumps({"dossier": dossier} if dossier is not None else {}),
    )


async def seed(world: World) -> None:
    ann, ben = world.people["ann"], world.people["ben"]
    stored = {
        "required_categories": [" As_Built ", "om_manual", "as_built", "9nine", ""],
        "require_punch_resolved": 0,
        "require_verified_evidence": "yes",
        "share_expires_in_days": 4000,
        "unknown": True,
    }
    # Rows of other modules' settings live outside "shared".
    for minute, table, values in (
        (
            1,
            "oe_integrations_webhook",
            {"name": "Bauherr", "url": "https://example.test/a", "user_id": ben},
        ),
        (
            2,
            "oe_integrations_webhook",
            {"name": "Aus", "url": "https://example.test/b", "is_active": False},
        ),
        (
            3,
            "oe_integrations_config",
            {"name": "Baustelle", "integration_type": "teams"},
        ),
        (4, "oe_integrations_config", {"name": "Post", "integration_type": "email"}),
    ):
        await world.add(
            table,
            project_id=world.projects["mine"],
            created_at=START + timedelta(minutes=minute),
            **{"user_id": ann, "is_active": True, **values},
        )
    await world.add(
        "oe_integrations_config",
        user_id=ann,
        name="Überall",
        integration_type="slack",
        is_active=True,
        project_id=None,
    )
    world.objects.update(
        co_stored=await package(world, "shared", stored),
        co_bare=await package(world, "mine", None),
        co_junk=await package(world, "own", ["not", "a", "mapping"]),
    )
    for project in ("company", "foreign", "archived"):
        await package(world, project, None)
    await checklist(world)


async def slot(world: World, key: str, order: int, of: str = "co_bare", **values: Any) -> str:
    row = {
        "title": key,
        "category": "other",
        "source_kind": "cde_document",
        "is_required": True,
    }
    return await world.fill(
        "oe_closeout_slot",
        package_id=world.objects[of],
        slot_key=key,
        ordinal=order,
        **row | {"metadata": json.dumps({"z": 1, "a": 2})} | values,
    )


async def checklist(world: World) -> None:
    """Three slots of my package: empty, bound and signed off."""
    document = await world.fill(
        "oe_documents_document",
        project_id=world.projects["mine"],
        name="Plan Süd.pdf",
    )
    elsewhere = await world.fill("oe_documents_document", project_id=world.projects["own"], name="fremd.pdf")
    empty, bound, signed = [await slot(world, key, order) for order, key in enumerate(("empty", "bound", "signed"))]
    for held, shown, verified in ((bound, None, False), (signed, document, True)):
        await world.fill(
            "oe_closeout_binding",
            slot_id=held,
            document_id=shown,
            external_url=None if shown else "https://example.test/warranty",
            is_verified=verified,
            verified_by=world.people["ben"] if verified else None,
            verified_at="2026-05-06T07:08:09+00:00" if verified else None,
        )
    world.objects.update(
        co_doc=document,
        co_elsewhere=elsewhere,
        sl_empty=empty,
        sl_bound=bound,
        sl_signed=signed,
        # In a project the manager may open, for the cases every route gets.
        sl_shared=await slot(world, "shared", 0, of="co_stored"),
    )
    await world.fill(
        "oe_closeout_binding",
        slot_id=world.objects["sl_shared"],
        external_url="https://example.test/manual",
        is_verified=False,
    )


async def built(world: World) -> None:
    await world.db.execute(
        "UPDATE oe_closeout_package SET package_key = 'x/dossier.zip', last_built_at = '2026-05-06', "
        "status = 'issued' WHERE id = $1",
        world.objects["co_bare"],
    )


SLOTS = API + "packages/{co_bare}/slots"
NEW_SLOT = {"slot_key": " fire ", "title": "Brandschutz", "metadata": {"z": 1, "a": 2}}
EDITED = {"UPDATE oe_closeout_slot": 1, "UPDATE oe_closeout_package": 1}
COUNTED = {"UPDATE oe_closeout_package": 1}
#: A package that was issued is counted and then put back in progress.
REOPENED = {"UPDATE oe_closeout_package": 2}


def add(label: str, expect: int = 201, sent: Any = None, path: str = SLOTS, **how) -> Case:
    body = NEW_SLOT if sent is None else sent
    return Case(f"add slot, {label}", path, method="POST", body=body, expect=expect, **how)


def act(label: str, method: str, record: str, tail: str = "", expect: int = 200, **how) -> Case:
    return Case(
        f"slot, {label}",
        API + f"slots/{record}{tail}",
        method=method,
        expect=expect,
        **how,
    )


def bind(label: str, sent: Any, expect: int = 200, record: str = "{sl_empty}", **how) -> Case:
    return act(f"bind {label}", "POST", record, "/bind", expect, body=sent, **how)


def verify(
    label: str,
    sent: Any,
    expect: int = 200,
    record: str = "{sl_bound}",
    who: str = "admin",
    **how,
) -> Case:
    return act(f"verify {label}", "POST", record, "/verify", expect, body=sent, who=who, **how)


NEW_BINDING = {"INSERT oe_closeout_binding": 1, "UPDATE oe_closeout_package": 1}
WRITE_CASES = [
    add("plain", leaves={"INSERT oe_closeout_slot": 1, "UPDATE oe_closeout_package": 1}),
    add(
        "built package",
        before=built,
        borrowed=True,
        leaves={"INSERT oe_closeout_slot": 1, **REOPENED},
    ),
    add(
        "generated",
        sent={
            "slot_key": "cobie",
            "title": "COBie",
            "source_kind": "generated",
            "generated_artifact": "cobie_xlsx",
            "is_required": False,
            "ordinal": 9,
        },
    ),
    add("taken key", 409, {"slot_key": "bound", "title": "Zweimal"}),
    add("blank key", 422, {"slot_key": "   ", "title": "Leer"}),
    add("no title", 422, {"slot_key": "x"}, by="python"),
    add(
        "unknown source",
        422,
        {"slot_key": "x", "title": "x", "source_kind": "fax"},
        by="python",
    ),
    add("viewer", 403, who="viewer"),
    add("someone else", 404, who="stranger"),
    add("unknown package", 404, path=API + f"packages/{UNKNOWN}/slots"),
    act(
        "edit",
        "PATCH",
        "{sl_empty}",
        body={"title": "Neu", "ordinal": 7, "metadata": {"b": 3}},
        leaves=EDITED,
    ),
    act(
        "edit nulls",
        "PATCH",
        "{sl_empty}",
        body={"title": None, "metadata": None},
        leaves=COUNTED,
    ),
    act(
        "edit the same",
        "PATCH",
        "{sl_bound}",
        body={"title": "bound", "metadata": {"a": 2}},
        leaves=COUNTED,
    ),
    act(
        "edit built",
        "PATCH",
        "{sl_signed}",
        body={"is_required": False},
        before=built,
        borrowed=True,
        leaves={"UPDATE oe_closeout_slot": 1, **REOPENED},
        by="python",
    ),
    act("edit viewer", "PATCH", "{sl_empty}", expect=403, body={}, who="viewer"),
    act("edit someone else", "PATCH", "{sl_empty}", expect=404, body={}, who="stranger"),
    act("edit unknown", "PATCH", UNKNOWN, expect=404, body={}),
    act(
        "delete",
        "DELETE",
        "{sl_signed}",
        expect=204,
        who="admin",
        leaves={
            "DELETE oe_closeout_slot": 1,
            "DELETE oe_closeout_binding": 1,
            "UPDATE oe_closeout_package": 1,
        },
    ),
    act("delete as editor", "DELETE", "{sl_empty}", expect=403),
    act("delete unknown", "DELETE", UNKNOWN, expect=404, who="admin"),
    bind("document", {"document_id": "{co_doc}"}, leaves=NEW_BINDING, by="python"),
    bind(
        "link, signed",
        {"external_url": " https://example.test/x ", "mark_verified": True},
        leaves=NEW_BINDING,
    ),
    bind(
        "replaces",
        {"document_id": "{co_doc}", "metadata": {"z": 1}},
        record="{sl_bound}",
        leaves={"DELETE oe_closeout_binding": 1, **NEW_BINDING},
        by="python",
    ),
    bind("nothing", {"external_url": "  "}, 422),
    bind("foreign document", {"document_id": "{co_elsewhere}"}, 404, by="python"),
    bind("unknown document", {"document_id": UNKNOWN}, 404, by="python"),
    bind("viewer", {"document_id": "{co_doc}"}, 403, who="viewer"),
    bind("unknown slot", {"document_id": "{co_doc}"}, 404, record=UNKNOWN, by="python"),
    bind("unknown slot, a link", {"external_url": "https://example.test/x"}, 404, record=UNKNOWN),
    act(
        "unbind",
        "POST",
        "{sl_bound}",
        "/unbind",
        leaves={"DELETE oe_closeout_binding": 1, **COUNTED},
    ),
    act("unbind empty", "POST", "{sl_empty}", "/unbind", leaves=COUNTED),
    act("unbind viewer", "POST", "{sl_bound}", "/unbind", 403, who="viewer"),
    act("unbind unknown", "POST", UNKNOWN, "/unbind", 404),
    verify(
        "on",
        {},
        leaves={"UPDATE oe_closeout_binding": 1, "UPDATE oe_closeout_package": 1},
    ),
    verify("off, already off", {"is_verified": False}, leaves=COUNTED),
    verify(
        "off",
        {"is_verified": False},
        record="{sl_signed}",
        leaves={"UPDATE oe_closeout_binding": 1, "UPDATE oe_closeout_package": 1},
        by="python",
    ),
    verify("no evidence", {}, 409, record="{sl_empty}"),
    verify("editor", {}, 403, who="ann"),
    verify("unknown", {}, 404, record=UNKNOWN),
]


def config(label: str, record: str, expect: int = 200, **how) -> Case:
    return Case(f"config, {label}", CONFIG.replace("{package_id}", record), expect=expect, **how)


def targets(label: str, project: str, expect: int = 200, **how) -> Case:
    return Case(
        f"targets, {label}",
        API + f"projects/{project}/dossier-targets",
        expect=expect,
        **how,
    )


EMPTY = [targets("none", "{shared}")]
CASES = [
    targets("none", "{shared}"),
    targets("of a project and my own", "{mine}"),
    targets("unknown project", UNKNOWN, 404),
    targets("no id", "nothing", 0, by="python"),
    config("stored", "{co_stored}"),
    config("defaults", "{co_bare}"),
    config("junk", "{co_junk}", who="lead"),
    config("someone else", "{co_stored}", 404, who="stranger"),
    config("unknown", UNKNOWN, 404, by="python"),
    config("no id", "nothing", 0, by="python"),
    *WRITE_CASES,
]

BASE |= {
    "DELETE " + API + "slots/{slot_id}": API + "slots/{sl_shared}",
    "POST " + API + "slots/{slot_id}/verify": API + "slots/{sl_shared}/verify",
}
PACKAGE = API + "packages/{package_id}/download"
BASE[PACKAGE] = PACKAGE.replace("{package_id}", "{co_stored}")


async def archived(world: World) -> None:
    """The archive of one package is there, that of another is not, a third was never built."""
    for name, project in (("co_stored", "shared"), ("co_junk", "own")):
        key = f"closeout/{world.projects[project]}/{world.objects[name]}.zip"
        await world.db.execute(
            "UPDATE oe_closeout_package SET package_key = $1 WHERE id = $2", key, world.objects[name]
        )
        if name == "co_stored":
            file = resolve_data_dir() / key
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"PK\x05\x06" + bytes(18) + b"compare" * 20000)


async def arrive(world: World) -> None:
    await archived(world)


def archive(label: str, record: str, expect: int = 200, **how) -> Case:
    return Case(f"archive, {label}", PACKAGE.replace("{package_id}", record), expect=expect, before=archived, **how)


CASES += [
    archive("built", "{co_stored}"),
    archive("a part is not sent", "{co_stored}", headers={"Range": "bytes=0-3"}),
    archive("never built", "{co_bare}", 409),
    archive("no longer there", "{co_junk}", 409, who="lead", by="python"),
    archive("someone else", "{co_stored}", 404, who="stranger"),
    archive("a role that is none", "{co_stored}", 403, who="nobody"),
    archive("no sign-in", "{co_stored}", 401, who=None),
    archive("unknown", UNKNOWN, 404, by="python"),
    archive("no id", "nothing", 0, by="python"),
]

VIEW = API + "packages/{package_id}"
OF_PROJECT = API + "projects/{project_id}/package"
BASE[VIEW] = VIEW.replace("{package_id}", "{co_stored}")


def view(label: str, record: str, expect: int = 200, **how) -> Case:
    return Case(f"package, {label}", VIEW.replace("{package_id}", record), expect=expect, **how)


def of_project(label: str, project: str, expect: int = 200, **how) -> Case:
    return Case(f"package of a project, {label}", OF_PROJECT.replace("{project_id}", project), expect=expect, **how)


def put(label: str, sent: Any, expect: int = 200, record: str = "{co_stored}", **how) -> Case:
    path = CONFIG.replace("{package_id}", record)
    return Case(f"put config, {label}", path, method="PUT", body=sent, expect=expect, **how)


CASES += [
    view("a slot with a link", "{co_stored}", check=lambda body: len(body["slots"]) == 1),
    # One slot shows a document, and Python says who may see it.
    view("a checklist", "{co_bare}", by="python"),
    view("built and issued", "{co_bare}", before=built, borrowed=True, by="python"),
    view("someone else", "{co_stored}", 404, who="stranger"),
    view("no sign-in", "{co_stored}", 401, who=None),
    view("unknown", UNKNOWN, 404, by="python"),
    view("no id", "nothing", 0, by="python"),
    of_project("a checklist", "{mine}", by="python"),
    of_project("no slots", "{own}", who="lead", check=lambda body: body["slots"] == []),
    of_project("someone else", "{shared}", 404, who="stranger"),
    of_project("unknown", UNKNOWN, 404),
    put("one field", {"require_punch_photos": True, "share_expires_in_days": 30}, leaves=COUNTED),
    put("the first time", {"required_categories": [" As_Built ", "as_built", ""]}, record="{co_bare}", leaves=COUNTED),
    put("only nulls", {"require_signed_acceptance": None}, record="{co_bare}", leaves=COUNTED),
    put("too many days", {"share_expires_in_days": 366}, 422, by="python"),
    put("viewer", {}, 403, who="viewer"),
    put("someone else", {}, 404, who="stranger"),
    put("unknown package", {}, 404, record=UNKNOWN),
]


def open_package(label: str, project: str, sent: dict, expect: int = 201, **how) -> Case:
    path = OF_PROJECT.replace("{project_id}", project)
    return Case(f"new package, {label}", path, method="POST", body=sent, expect=expect, **how)


async def unpacked(world: World) -> None:
    """The shared project has no package yet."""
    await world.db.execute("DELETE FROM oe_closeout_package WHERE id = $1", world.objects["co_stored"])


SEEDED = {"INSERT oe_closeout_package": 1, "UPDATE oe_closeout_package": 1, "INSERT oe_closeout_slot": 9}

CASES += [
    open_package("there is one already", "{mine}", {"project_type": "custom", "title": "Other"}, leaves={}),
    open_package("the commercial list", "{shared}", {}, before=unpacked, leaves=SEEDED),
    open_package(
        "a custom list with a title",
        "{shared}",
        {"project_type": "custom", "title": "Übergabe Haus B"},
        before=unpacked,
        leaves={"INSERT oe_closeout_package": 1, "UPDATE oe_closeout_package": 1, "INSERT oe_closeout_slot": 3},
    ),
    open_package(
        "residential, an optional slot and an empty title",
        "{shared}",
        {"project_type": "residential", "title": ""},
        before=unpacked,
        leaves={"INSERT oe_closeout_package": 1, "UPDATE oe_closeout_package": 1, "INSERT oe_closeout_slot": 8},
    ),
    open_package("unknown type", "{shared}", {"project_type": "industrial"}, 422, by="python"),
    open_package("type null", "{shared}", {"project_type": None}, 422, by="python"),
    open_package("title too long", "{shared}", {"title": "x" * 256}, 422, by="python"),
    open_package("viewer", "{mine}", {}, 403, who="viewer"),
    open_package("someone else", "{shared}", {}, 404, who="stranger"),
    open_package("unknown project", UNKNOWN, {}, 404),
]

BODY = {"POST " + OF_PROJECT: {}}
