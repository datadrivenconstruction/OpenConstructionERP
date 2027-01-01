"""BIM: quantity rules, element groups, links of a bill line and how much of a model is covered."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, Reader, World

ROOT = "/api/v1/bim-hub/"
LINKS, MAPS = ROOT + "links/", ROOT + "quantity-maps/"
GROUPS, COVERAGE = ROOT + "element-groups/", ROOT + "coverage-summary/"

FEDERATIONS, ASSETS = ROOT + "federations/", ROOT + "assets"

TABLES = [
    "oe_bim_federation_version",
    "oe_bim_federation_model",
    "oe_bim_federation",
    "oe_documents_bim_link",
    "oe_documents_document",
    "oe_validation_report",
    "oe_tasks_task",
    "oe_schedule_activity",
    "oe_schedule_schedule",
    "oe_bim_boq_link",
    "oe_bim_element_group",
    "oe_bim_quantity_map",
    "oe_bim_element",
    "oe_bim_model",
    "oe_boq_position",
    "oe_boq_boq",
]
QUERY = {
    LINKS: "?boq_position_id={wall}",
    GROUPS: "?project_id={shared}",
    COVERAGE: "?project_id={shared}",
    FEDERATIONS: "?project_id={shared}",
    ASSETS: "?project_id={shared}",
}
START = datetime(2026, 3, 1, 8, 30, 15, 250000, tzinfo=UTC)


async def seed(world: World) -> None:
    ticks = iter(range(1, 10_000))

    async def add(table: str, **values: Any) -> str:
        moment = START + timedelta(seconds=next(ticks))
        row = {key: json.dumps(v, ensure_ascii=False) if isinstance(v, dict | list) else v for key, v in values.items()}
        return await world.add(table, **{"created_at": moment, "updated_at": moment, **row})

    elements: dict[str, list[str]] = {}
    models: dict[str, str] = {}
    for project in ("shared", "mine", "foreign", "own", "archived"):
        models[project] = await add(
            "oe_bim_model",
            project_id=world.projects[project],
            name=f"Model Ü {project}",
            version="1",
            status="ready",
            element_count=5,
            storey_count=1,
        )
        elements[project] = [
            await add(
                "oe_bim_element",
                model_id=models[project],
                stable_id=f"{project}-{i}",
                element_type=(None, "Wall", "Slab", "Wall", "")[i],
                name=None if i == 0 else f"element {i}",
            )
            for i in range(5)
        ]
    world.objects.update({f"model_{project}": model for project, model in models.items()})
    # Uploads that never finished, one still young and one that has an element.
    for status, count, age in (("processing", 0, 48), ("processing", 0, 0), ("processing", 3, 48), ("error", 0, 48)):
        made = datetime.now(UTC) - timedelta(hours=age, minutes=5)
        await add(
            "oe_bim_model",
            project_id=world.projects["own"],
            name=f"upload {status} {count} {age}",
            version="1",
            status=status,
            element_count=count,
            storey_count=0,
            created_at=made,
            updated_at=made,
        )

    bill = await add(
        "oe_boq_boq",
        project_id=world.projects["shared"],
        name="BIM bill",
        description="",
        status="draft",
        metadata={},
    )
    positions = []
    for i, rate in enumerate(("10", "0", "0.00", "")):
        positions.append(
            await add(
                "oe_boq_position",
                boq_id=bill,
                ordinal=f"{i:02}",
                description=f"Wall {i}",
                unit="m2",
                quantity="2",
                unit_rate=rate,
                total="0",
                source="manual",
                validation_status="pending",
                sort_order=i,
                metadata={},
            )
        )
    world.objects["wall"], world.objects["bare"] = positions[0], positions[3]

    ours = elements["shared"]
    tracked = (
        ("shared", "P-01", "Pump", "Pumpe Süd", {"manufacturer": "Müller", "serial_number": "SN-1", "power_kw": 5.5}),
        ("shared", "p-02", "Pump", None, {"operational_status": "active", "asset_tag": "AT_7", "model": "X"}),
        ("shared", "A-03", "Door", "Tür", None),
        ("shared", "A-04", None, None, {"operational_status": "retired", "warranty_until": "2030-01-01", "tags": [1]}),
    )
    for project, stable, kind, name, info in tracked:
        await add(
            "oe_bim_element",
            model_id=models[project],
            stable_id=stable,
            element_type=kind,
            name=name,
            storey="EG",
            discipline="MEP" if info else None,
            asset_info="null" if info is None else info,
            is_tracked_asset=True,
        )
    for i, (position, element) in enumerate(((0, 0), (0, 1), (1, 1), (2, 2))):
        await add(
            "oe_bim_boq_link",
            boq_position_id=positions[position],
            bim_element_id=ours[element],
            link_type="manual" if i % 2 else "rule_based",
            confidence=None if i else "0.90",
            rule_id="r-1" if i == 0 else None,
            created_by=world.people["ann"] if i == 0 else None,
            metadata={"note": "Ü", "share": 0.5} if i == 0 else {},
        )

    for i, project in enumerate((None, "shared", "mine", "foreign", "own", "archived", None)):
        world.objects[f"map_{i}"] = await add(
            "oe_bim_quantity_map",
            project_id=None if project is None else world.projects[project],
            name=f"rule {i}",
            name_translations={"de": "Regel Ü", "bg": "Правило"} if i == 1 else None,
            element_type_filter="Wall" if i % 2 else None,
            property_filter={"material": "concrete", "thickness": 240} if i == 1 else None,
            quantity_source="area_m2",
            multiplier="1.050",
            unit="m2" if i else None,
            waste_factor_pct="0",
            boq_target={"position_id": positions[0], "auto_create": False} if i == 1 else None,
            is_active=i != 6,
            metadata={},
        )

    groups = (
        ("shared", None, "walls", False, {}, ours[:3], 3),
        ("shared", models["shared"], "of one model", False, {"element_type": "Wall"}, [ours[1]], 1),
        ("shared", None, "follows nothing", True, {}, [], 0),
        ("own", None, "follows walls", True, {"element_type": "Wall"}, [], 0),
    )
    for n, (project, model, name, dynamic, criteria, members, count) in enumerate(groups):
        world.objects[f"group_{n}"] = await add(
            "oe_bim_element_group",
            project_id=world.projects[project],
            model_id=model,
            name=name,
            description="Wände" if count else None,
            folder="a" if model else None,
            is_dynamic=dynamic,
            filter_criteria=criteria,
            element_ids=members,
            element_count=count,
            color="#ff0000" if count else None,
            metadata={},
        )

    project = world.projects["shared"]
    for i, ids in enumerate(([ours[0], ours[1]], [ours[1], "", "loose"], [], {"a": ours[2]})):
        await add(
            "oe_tasks_task",
            project_id=project,
            task_type="task",
            title=f"task {i}",
            status="open",
            priority="normal",
            is_private=False,
            bim_element_ids=ids,
        )
    schedule = await add("oe_schedule_schedule", project_id=project, name="plan", description="", status="draft")
    for i, ids in enumerate(([ours[3]], None, [ours[3], ours[4]])):
        await add(
            "oe_schedule_activity",
            schedule_id=schedule,
            name=f"activity {i}",
            description="",
            wbs_code=str(i),
            start_date="2026-03-01",
            end_date="2026-03-02",
            duration_days=1,
            progress_pct="0",
            status="planned",
            activity_type="task",
            color="#000000",
            sort_order=i,
            bim_element_ids=ids,
        )
    results = [
        {"element_ref": ours[0]},
        {"element_ref": "", "element_id": ours[1]},
        {"element_ref": None, "element_id": ours[1]},
        {"element_id": ours[2]},
        {"element_ref": 7, "element_id": ours[3]},
        {"element_ref": ""},
        {"message": "neither"},
    ]
    for kind in ("bim", "boq"):
        await add(
            "oe_validation_report",
            project_id=project,
            target_type=kind,
            target_id=models["shared"],
            rule_set="bim",
            status="passed",
            total_rules=1,
            passed_count=1,
            warning_count=0,
            error_count=0,
            results=results if kind == "bim" else [{"element_ref": ours[4]}],
        )
    document = await add(
        "oe_documents_document",
        project_id=project,
        name="detail.pdf",
        description="",
        category="drawing",
        file_size=1,
        mime_type="application/pdf",
        file_path="x/detail.pdf",
        version=1,
        uploaded_by=world.people["ann"],
        tags=[],
        metadata={},
    )
    for element in ours[:2]:
        await add("oe_documents_bim_link", document_id=document, bim_element_id=element, link_type="manual")

    for i, project in enumerate(("shared", "shared", "foreign")):
        federation = await add(
            "oe_bim_federation",
            project_id=world.projects[project],
            name=f"Federation Ü {i}",
            description="Koordination" if i == 0 else None,
            origin_offset={"x": 0, "y": 1.5, "z": -2},
            shared_units="m",
            # The first one has three saved versions.
            version_number=3 if i == 0 else i,
        )
        world.objects[f"federation_{project}_{i}"] = federation
        if i == 1:
            continue
        for order, model in ((1, "mine"), (0, project)):
            await add(
                "oe_bim_federation_model",
                federation_id=federation,
                bim_model_id=models[model],
                discipline="architecture",
                color_hint="#00ff00" if order else None,
                visible=bool(order),
                z_order=order,
                opacity=0.5 if order else 1.0,
                pin_mode="pinned",
                update_notice={"newer": "2"} if order else None,
            )

    world.objects["model_newer"] = await add(
        "oe_bim_model",
        project_id=world.projects["mine"],
        name="Model Ü newer",
        version="2",
        status="ready",
        element_count=0,
        storey_count=0,
    )
    own = world.objects["federation_mine"] = await add(
        "oe_bim_federation",
        project_id=world.projects["mine"],
        name="Federation of mine",
        origin_offset={"x": 0.0, "y": 0.0, "z": 0.0},
        shared_units="m",
        version_number=1,
    )
    await add(
        "oe_bim_federation_model",
        federation_id=own,
        bim_model_id=models["mine"],
        discipline="other",
        visible=True,
        z_order=0,
        opacity=1.0,
        pin_mode="pinned",
    )
    entry = {"bim_model_id": models["mine"], "discipline": "mep", "visible": False, "opacity": 0.5, "z_order": 2}
    await add(
        "oe_bim_federation_version",
        federation_id=own,
        version_number=1,
        composition={"origin_offset": {"x": 1.5, "y": 0.0, "z": 0.0}, "members": [entry]},
    )

    for number, composition in enumerate(({"members": [{"a": 1}, {"a": 2}]}, {"members": []}, {}), start=1):
        await add(
            "oe_bim_federation_version",
            federation_id=world.objects["federation_shared_0"],
            version_number=number,
            label="Stand Ü" if number == 1 else None,
            note=None,
            created_by=world.people["ann"] if number < 3 else None,
            composition=composition,
        )


def paged(rows: int, total: int) -> object:
    return lambda body: len(body["items"]) == rows and body["total"] == total


def listed(expected: int) -> object:
    return lambda body: len(body["items"]) == expected and body["total"] == expected


def covered(**expected: object) -> object:
    return lambda body: all(body[key] == value for key, value in expected.items())


# Only the people of the project may clean it up.
READERS = {"POST " + ROOT + "cleanup-stale/": Reader(("lead",), refused=404)}
STALE = "/api/v1/bim-hub/cleanup-stale/?project_id={own}"


def cleanup(name: str, query: str = "", expect: int = 200, gone: int = 0, **how) -> Case:
    how.setdefault("who", "lead")
    how.setdefault("leaves", {"DELETE oe_bim_model": gone} if gone else {})
    return Case(f"cleanup {name}", STALE + query, method="POST", expect=expect, **how)


CLEANUPS = [
    cleanup("of an hour", gone=1),
    cleanup("of any age", "&max_age_hours=0", gone=2),
    cleanup("of old ones only", "&max_age_hours=100"),
    cleanup("a negative age", "&max_age_hours=-1", 422, by="python"),
    cleanup("as viewer", expect=403, who="viewer"),
    cleanup("from outside", expect=404, who="stranger", by="python"),
]

EMPTY = [
    Case("no quantity rules", MAPS, check=lambda body: body == {"items": [], "total": 0}),
    Case("no groups", GROUPS + "?project_id={shared}", check=lambda body: body == []),
    Case("nothing to cover", COVERAGE + "?project_id={shared}", check=lambda body: body["elements_total"] == 0),
    Case("no assets", ASSETS + "?project_id={shared}", check=lambda body: body["total"] == 0),
    Case("no federations", FEDERATIONS + "?project_id={shared}", check=lambda body: body == {"items": [], "total": 0}),
]
def write(name: str, method: str, path: str, body: Any = None, expect: int = 200, **how) -> Case:
    how.setdefault("leaves", {})
    if expect >= 400:
        how.setdefault("by", "python")
    return Case(name, path, method=method, body=body, expect=expect, **how)


def post(name: str, path: str, body: Any = None, expect: int = 201, **how) -> Case:
    return write(name, "POST", path, body, expect, **how)


FEDERATION = FEDERATIONS + "{federation_shared_0}"
BARE = FEDERATIONS + "{federation_shared_1}"
PART = FEDERATION + "/models/{model_mine}"
NEW = {"project_id": "{shared}", "name": " Koordination Ü ", "origin_offset": {"x": 2, "y": -1.25}}
RULE = {"project_id": "{shared}", "name": "Wände Ü", "quantity_source": "area_m2"}
UPLOAD = {"project_id": "{shared}", "name": "Modell Ü"}
GROUP = {"name": " Decken Ü ", "is_dynamic": False, "element_ids": [], "folder": "a", "color": "#2979ff"}

WRITES = [
    post("federation new", FEDERATIONS, NEW, leaves={"INSERT oe_bim_federation": 1}),
    post("federation of a taken name", FEDERATIONS, {**NEW, "name": "federation ü 0"}, 409),
    post("federation without a name", FEDERATIONS, {"project_id": "{shared}", "name": "  "}, 422),
    post("federation, a fourth axis", FEDERATIONS, {**NEW, "origin_offset": {"w": 1}}, 422),
    post("federation of no project", FEDERATIONS, {**NEW, "project_id": "{unknown}"}, 404),
    post("federation as viewer", FEDERATIONS, NEW, 403, who="viewer"),
    write(
        "federation renamed",
        "PUT",
        FEDERATION,
        {"name": "Neu", "description": None},
        leaves={"UPDATE oe_bim_federation": 1},
    ),
    write("federation, nothing sent", "PUT", FEDERATION, {}),
    write("federation, its own name", "PUT", FEDERATION, {"name": "Federation Ü 0"}, leaves=None),
    write("federation, no name", "PUT", FEDERATION, {"name": None}, 422),
    write("no federation to change", "PUT", FEDERATIONS + "{unknown}", {}, 404),
    write("federation changed from outside", "PUT", FEDERATION, {}, 404, who="stranger"),
    write(
        "federation gone",
        "DELETE",
        FEDERATION,
        expect=204,
        leaves={
            "DELETE oe_bim_federation": 1,
            "DELETE oe_bim_federation_model": 2,
            "DELETE oe_bim_federation_version": 3,
        },
    ),
    write("no federation to delete", "DELETE", FEDERATIONS + "{unknown}", expect=404),
    write("federation deleted as viewer", "DELETE", FEDERATION, expect=403, who="viewer"),
    post(
        "member new",
        BARE + "/models",
        {"bim_model_id": "{model_shared}", "discipline": "mep", "opacity": 0.5},
        leaves={"INSERT oe_bim_federation_model": 1},
    ),
    post("member twice", FEDERATION + "/models", {"bim_model_id": "{model_shared}"}, 409),
    post("member of another project", BARE + "/models", {"bim_model_id": "{model_mine}"}, 400),
    post("member that is no model", BARE + "/models", {"bim_model_id": "{unknown}"}, 404),
    post("member too faint", BARE + "/models", {"bim_model_id": "{model_shared}", "opacity": 0}, 422),
    write(
        "member changed",
        "PATCH",
        PART,
        {"visible": False, "z_order": 4, "color_hint": None},
        leaves={"UPDATE oe_bim_federation_model": 1},
    ),
    write("member unchanged", "PATCH", PART, {"z_order": 1}),
    write("member, a colour by name", "PATCH", PART, {"color_hint": "red"}, 422),
    write("no member to change", "PATCH", BARE + "/models/{model_shared}", {}, 404),
    write("member gone", "DELETE", PART, expect=204, leaves={"DELETE oe_bim_federation_model": 1}),
    write("no member to remove", "DELETE", BARE + "/models/{model_shared}", expect=404),
    post(
        "version saved",
        FEDERATION + "/versions",
        {"label": " Stand Ü ", "note": "n"},
        leaves={"INSERT oe_bim_federation_version": 1, "UPDATE oe_bim_federation": 1},
    ),
    post(
        "version of nothing",
        BARE + "/versions",
        {},
        leaves={"INSERT oe_bim_federation_version": 1, "UPDATE oe_bim_federation": 1},
    ),
    post("version, label too long", FEDERATION + "/versions", {"label": "x" * 256}, 422),
    post("version of no federation", FEDERATIONS + "{unknown}/versions", {}, 404),
    post("version saved as viewer", FEDERATION + "/versions", {}, 403, who="viewer"),
    # The saved compositions of the seed have members without an id, which Python skips.
    write("restore of an odd composition", "POST", FEDERATION + "/versions/1/restore", leaves=None, by="python"),
    write("restore of an empty composition", "POST", FEDERATION + "/versions/3/restore", by="python", leaves=None),
    write("restore of no version", "POST", FEDERATION + "/versions/99/restore", expect=404),
    write("member switched to itself", "POST", FEDERATION + "/models/{model_shared}/switch",
          {"target_model_id": "{model_shared}"}),
    write(
        "member switched",
        "POST",
        FEDERATIONS + "{federation_mine}/models/{model_mine}/switch",
        {"target_model_id": "{model_newer}"},
        leaves={
            "UPDATE oe_bim_federation_model": 1,
            "INSERT oe_bim_federation_version": 1,
            "UPDATE oe_bim_federation": 1,
        },
    ),
    write(
        "version restored",
        "POST",
        FEDERATIONS + "{federation_mine}/versions/1/restore",
        leaves={
            "UPDATE oe_bim_federation_model": 1,
            "INSERT oe_bim_federation_version": 1,
            "UPDATE oe_bim_federation": 2,
        },
    ),
    write("member switched to another project", "POST", PART + "/switch", {"target_model_id": "{model_foreign}"}, 404),
    write("no member to switch", "POST", BARE + "/models/{model_shared}/switch", {}, 404),
    post("group new", GROUPS + "?project_id={shared}", GROUP, leaves={"INSERT oe_bim_element_group": 1}),
    post("group of a taken name", GROUPS + "?project_id={shared}", {**GROUP, "name": "walls"}, 409),
    post("group, a colour by name", GROUPS + "?project_id={shared}", {**GROUP, "color": "red"}, 422),
    post("group of a model elsewhere", GROUPS + "?project_id={shared}", {**GROUP, "model_id": "{model_own}"}, 404),
    post("group of a foreign project", GROUPS + "?project_id={foreign}", GROUP, 404, who="stranger"),
    post("group as viewer", GROUPS + "?project_id={shared}", GROUP, 403, who="viewer"),
    post("group that follows", GROUPS + "?project_id={shared}", {"name": "dyn"}, by="python", leaves=None),
    write(
        "group changed",
        "PATCH",
        GROUPS + "{group_0}",
        {"name": "Wände", "folder": " ", "color": "", "element_ids": [], "metadata": {"a": 1}},
        leaves={"UPDATE oe_bim_element_group": 1},
    ),
    write("group unchanged", "PATCH", GROUPS + "{group_0}", {"name": "walls"}),
    write("group, no name", "PATCH", GROUPS + "{group_0}", {"name": None}, 409),
    write("no group to change", "PATCH", GROUPS + "{unknown}", {}, 404),
    write("group gone", "DELETE", GROUPS + "{group_0}", expect=204, leaves={"DELETE oe_bim_element_group": 1}),
    write("no group to delete", "DELETE", GROUPS + "{unknown}", expect=404),
    write("group deleted from outside", "DELETE", GROUPS + "{group_0}", expect=404, who="stranger"),
    post("rule new", MAPS, RULE, leaves={"INSERT oe_bim_quantity_map": 1}),
    post(
        "rule with every field",
        MAPS,
        {
            **RULE,
            "name_translations": {"de": "Wände", "bg": "Стени"},
            "multiplier": " 1.10 ",
            "waste_factor_pct": "5",
            "boq_target": {"position_id": "{wall}", "auto_create": False},
            "metadata": {"element_group_id": "{group_0}", "b": 1, "a": "Ü"},
        },
        leaves={"INSERT oe_bim_quantity_map": 1},
    ),
    post("rule, factor of nothing", MAPS, {**RULE, "multiplier": "0"}, 422),
    post("rule, waste over all", MAPS, {**RULE, "waste_factor_pct": "101"}, 422),
    post("rule of a group elsewhere", MAPS, {**RULE, "metadata": {"element_group_id": "{group_3}"}}, 422),
    post("rule without a source", MAPS, {"name": "x"}, 422),
    post("rule as viewer", MAPS, RULE, 403, who="viewer"),
    write(
        "rule changed",
        "PATCH",
        MAPS + "{map_1}",
        {"multiplier": "2", "name_translations": None, "metadata": {"z": 1}},
        leaves={"UPDATE oe_bim_quantity_map": 1},
    ),
    write("rule, nothing sent", "PATCH", MAPS + "{map_1}", {}),
    write("rule of no project", "PATCH", MAPS + "{map_0}", {"name": "x"}, 404),
    write("no rule to change", "PATCH", MAPS + "{unknown}", {}, 404),
    post("model new", ROOT, UPLOAD, leaves={"INSERT oe_bim_model": 1}),
    post(
        "model ready",
        ROOT,
        {**UPLOAD, "status": "ready", "bounding_box": {"min": [0, 0], "max": [1, 2]}, "metadata": {"b": 1, "a": 2}},
        leaves={"INSERT oe_bim_model": 1},
    ),
    post(
        "model in conversion",
        ROOT,
        {**UPLOAD, "metadata": {"conversion_stage": "parse", "conversion_timeout_s": 600}},
        leaves={"INSERT oe_bim_model": 1},
    ),
    post("model without a name", ROOT, {"project_id": "{shared}"}, 422),
    post("model of no project", ROOT, {**UPLOAD, "project_id": "{unknown}"}, 404),
    write(
        "model changed",
        "PATCH",
        ROOT + "{model_shared}",
        {"name": "Neu", "element_count": 7, "discipline": None, "metadata": {"note": "Ü"}},
        leaves={"UPDATE oe_bim_model": 1},
    ),
    write("model, nothing sent", "PATCH", ROOT + "{model_shared}", {}),
    write("model, no status", "PATCH", ROOT + "{model_shared}", {"status": None}, 500),
    write("no model to change", "PATCH", ROOT + "{unknown}", {}, 404),
    write("model changed from outside", "PATCH", ROOT + "{model_shared}", {}, 404, who="stranger"),
]
CASES = [
    Case("links of a line", LINKS + "?boq_position_id={wall}", check=listed(2)),
    Case("links of a line without any", LINKS + "?boq_position_id={bare}", check=listed(0)),
    Case("links of no line", LINKS + "?boq_position_id={unknown}", expect=404, by="python"),
    Case("links without a line", LINKS, expect=422, by="python"),
    Case("links of a foreign line", LINKS + "?boq_position_id={wall}", who="stranger", expect=404, by="python"),
    Case("quantity rules", MAPS),
    Case("quantity rules of nobody's project", MAPS, who="stranger"),
    Case("quantity rules, administrator", MAPS, who="admin", check=lambda body: body["total"] == 7),
    Case("quantity rules page", MAPS + "?offset=1&limit=2", check=lambda body: len(body["items"]) == 2),
    Case("quantity rules past the end", MAPS + "?offset=100", check=lambda body: body["items"] == []),
    Case("quantity rules, limit of nothing", MAPS + "?limit=0", expect=422, by="python"),
    Case("quantity rules, limit too large", MAPS + "?limit=501", expect=422, by="python"),
    Case("quantity rules, bad offset", MAPS + "?offset=-1", expect=422, by="python"),
    Case("groups", GROUPS + "?project_id={shared}", check=lambda body: len(body) == 3),
    Case(
        "groups of a model", GROUPS + "?project_id={shared}&model_id={model_shared}", check=lambda body: len(body) == 3
    ),
    Case(
        "groups of another model", GROUPS + "?project_id={shared}&model_id={unknown}", check=lambda body: len(body) == 2
    ),
    Case("groups of an empty project", GROUPS + "?project_id={company}", who="lead", check=lambda body: body == []),
    Case("groups that follow a filter", GROUPS + "?project_id={own}", who="lead", by="python"),
    Case("groups of a foreign project", GROUPS + "?project_id={foreign}", who="stranger", expect=404, by="python"),
    Case("groups of no project", GROUPS + "?project_id={unknown}", expect=404, by="python"),
    Case("groups without a project", GROUPS, expect=422, by="python"),
    Case(
        "coverage",
        COVERAGE + "?project_id={shared}",
        check=covered(
            elements_total=9,
            elements_linked_to_boq=3,
            elements_costed=3,
            elements_validated=3,
            elements_with_documents=2,
        ),
    ),
    # Tasks and activities of other modules in this project name elements as well.
    Case(
        "coverage by activities",
        COVERAGE + "?project_id={shared}",
        check=lambda body: body["elements_with_activities"] >= 2,
    ),
    Case("coverage by tasks", COVERAGE + "?project_id={shared}", check=lambda body: body["elements_with_tasks"] >= 3),
    Case("coverage of my project", COVERAGE + "?project_id={mine}", check=covered(elements_linked_to_boq=0)),
    Case(
        "coverage of an empty project", COVERAGE + "?project_id={company}", who="lead", check=covered(elements_total=0)
    ),
    Case("coverage of a foreign project", COVERAGE + "?project_id={foreign}", who="stranger", expect=404, by="python"),
    Case("coverage of no project", COVERAGE + "?project_id={unknown}", expect=404, by="python"),
    Case("coverage without a project", COVERAGE, expect=422, by="python"),
    Case("federations", FEDERATIONS + "?project_id={shared}", check=listed(2)),
    Case("federations page", FEDERATIONS + "?project_id={shared}&offset=1&limit=1"),
    Case("federations of an empty project", FEDERATIONS + "?project_id={company}", who="lead", check=listed(0)),
    Case(
        "federations of a foreign project",
        FEDERATIONS + "?project_id={foreign}",
        who="stranger",
        expect=404,
        by="python",
    ),
    Case("federations, limit too large", FEDERATIONS + "?project_id={shared}&limit=501", expect=422, by="python"),
    Case("federation", FEDERATIONS + "{federation_shared_0}", check=lambda body: len(body["members"]) == 2),
    Case("federation without members", FEDERATIONS + "{federation_shared_1}", check=lambda body: body["members"] == []),
    Case("foreign federation", FEDERATIONS + "{federation_foreign_2}", who="stranger", expect=404, by="python"),
    Case("no such federation", FEDERATIONS + "{unknown}", expect=404, by="python"),
    Case("federation, no sign-in", FEDERATIONS + "{federation_shared_0}", who=None, expect=401),
    Case("versions", FEDERATIONS + "{federation_shared_0}/versions", check=paged(3, 3)),
    Case("versions page", FEDERATIONS + "{federation_shared_0}/versions?offset=1&limit=1", check=paged(1, 3)),
    Case("versions of a federation without any", FEDERATIONS + "{federation_shared_1}/versions", check=paged(0, 0)),
    Case(
        "versions of a foreign federation",
        FEDERATIONS + "{federation_foreign_2}/versions",
        who="stranger",
        expect=404,
        by="python",
    ),
    Case("versions of no federation", FEDERATIONS + "{unknown}/versions", expect=404, by="python"),
    Case(
        "versions, limit too large", FEDERATIONS + "{federation_shared_0}/versions?limit=501", expect=422, by="python"
    ),
    Case("assets", ASSETS + "?project_id={shared}", check=paged(4, 4)),
    Case("assets page", ASSETS + "?project_id={shared}&offset=1&limit=2", check=paged(2, 4)),
    Case("assets past the end", ASSETS + "?project_id={shared}&offset=50", check=paged(0, 4)),
    Case("assets of a kind", ASSETS + "?project_id={shared}&element_type=Pump", check=paged(2, 2)),
    Case("assets of an empty kind", ASSETS + "?project_id={shared}&element_type=", check=paged(0, 0)),
    Case("assets in use", ASSETS + "?project_id={shared}&operational_status=active", check=paged(1, 1)),
    Case("assets by maker", ASSETS + "?project_id={shared}&search=%20M%C3%9CLL%20", check=paged(1, 1)),
    Case("assets by number", ASSETS + "?project_id={shared}&search=sn-1", check=paged(1, 1)),
    Case("assets by tag", ASSETS + "?project_id={shared}&search=at_7", check=paged(1, 1)),
    Case("assets by any sign", ASSETS + "?project_id={shared}&search=%25", check=paged(4, 4)),
    Case("assets by blanks", ASSETS + "?project_id={shared}&search=%20", check=paged(4, 4)),
    Case("assets by nothing", ASSETS + "?project_id={shared}&search=", expect=422, by="python"),
    Case("assets, limit too large", ASSETS + "?project_id={shared}&limit=501", expect=422, by="python"),
    Case("assets of an empty project", ASSETS + "?project_id={company}", who="lead", check=paged(0, 0)),
    Case("assets of a foreign project", ASSETS + "?project_id={foreign}", who="stranger", expect=404, by="python"),
    Case("assets of no project", ASSETS + "?project_id={unknown}", expect=404, by="python"),
    Case("assets without a project", ASSETS, expect=422, by="python"),
    Case("assets, no sign-in", ASSETS + "?project_id={shared}", who=None, expect=401),
    Case("coverage, no sign-in", COVERAGE + "?project_id={shared}", who=None, expect=401),
    *CLEANUPS,
    *WRITES,
]
