"""BIM: quantity rules, element groups, links of a bill line and how much of a model is covered."""

import json
import re
import shutil
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.core.storage import get_storage_backend
from kit import Case, Reader, World

ROOT = "/api/v1/bim-hub/"
LINKS, MAPS = ROOT + "links/", ROOT + "quantity-maps/"
GROUPS, COVERAGE = ROOT + "element-groups/", ROOT + "coverage-summary/"

FEDERATIONS, ASSETS = ROOT + "federations/", ROOT + "assets"

TABLES = [
    "oe_progress_entry",
    "oe_requirements_item",
    "oe_requirements_set",
    "oe_cde_revision",
    "oe_cde_container",
    "oe_bim_model_diff",
    "oe_clash_run",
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
    ROOT
    + "upload-duplicates/": "?project_id={shared}&file_name=model.ifc&file_size=10",
}
MODEL, SHARED_FED = (
    ROOT + "models/{model_shared}/",
    FEDERATIONS + "{federation_shared_0}/",
)
#: What the general cases of a route ask for: records that the caller of those cases may open.
BASE = {
    "GET " + ROOT + "models/{model_id}/" + part: MODEL + part
    for part in (
        "boq-links/",
        "unlinked-elements/",
        "quantity-rule-offer/",
        "schema/",
    )
}
BASE |= {
    "GET " + FEDERATIONS + "{federation_id}/" + part: SHARED_FED + part
    for part in (
        "type-tree",
        "health",
        "snapshot",
        "context",
        "alignment",
        "validation",
        "updates",
    )
}
BASE |= {
    "GET " + ROOT + "{model_id}": ROOT + "{model_shared}",
    "GET " + ROOT + "smart-views/properties": ROOT
    + "smart-views/properties?model_id={model_shared}",
    # One element of the model carries asset details stored as null, which Python cannot answer.
    "GET " + ROOT + "models/{model_id}/elements/": MODEL
    + "elements/?element_type=Wall",
    "GET " + FEDERATIONS + "{federation_id}/clash-runs": SHARED_FED + "clash-runs",
    "POST " + FEDERATIONS + "{federation_id}/autolink-cde": SHARED_FED + "autolink-cde",
    "PATCH " + ROOT + "assets/{element_id}/asset-info": ROOT
    + "assets/{el_shared}/asset-info",
    "GET " + FEDERATIONS + "{federation_id}/versions/{version_number}": SHARED_FED
    + "versions/1",
    "GET " + ROOT + "elements/{element_id}": ROOT + "elements/{el_shared}",
    "GET " + ROOT + "elements/{element_id}/context": ROOT
    + "elements/{el_shared}/context",
    "GET " + ROOT + "diffs/{diff_id}": ROOT + "diffs/{diff_shared}",
    "POST " + ROOT + "models/{model_id}/elements/by-ids/": MODEL + "elements/by-ids/",
}
START = datetime(2026, 3, 1, 8, 30, 15, 250000, tzinfo=UTC)


async def seed(world: World) -> None:
    ticks = iter(range(1, 10_000))

    async def add(table: str, **values: Any) -> str:
        moment = START + timedelta(seconds=next(ticks))
        row = {
            key: json.dumps(v, ensure_ascii=False) if isinstance(v, dict | list) else v
            for key, v in values.items()
        }
        return await world.fill(
            table, **{"created_at": moment, "updated_at": moment, **row}
        )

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
    world.objects.update(
        {f"model_{project}": model for project, model in models.items()}
    )
    # Uploads that never finished, one still young and one that has an element.
    for status, count, age in (
        ("processing", 0, 48),
        ("processing", 0, 0),
        ("processing", 3, 48),
        ("error", 0, 48),
    ):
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
        (
            "shared",
            "P-01",
            "Pump",
            "Pumpe Süd",
            {"manufacturer": "Müller", "serial_number": "SN-1", "power_kw": 5.5},
        ),
        (
            "shared",
            "p-02",
            "Pump",
            None,
            {"operational_status": "active", "asset_tag": "AT_7", "model": "X"},
        ),
        ("shared", "A-03", "Door", "Tür", None),
        (
            "shared",
            "A-04",
            None,
            None,
            {
                "operational_status": "retired",
                "warranty_until": "2030-01-01",
                "tags": [1],
            },
        ),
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

    for i, project in enumerate(
        (None, "shared", "mine", "foreign", "own", "archived", None)
    ):
        world.objects[f"map_{i}"] = await add(
            "oe_bim_quantity_map",
            project_id=None if project is None else world.projects[project],
            name=f"rule {i}",
            name_translations={"de": "Regel Ü", "bg": "Правило"} if i == 1 else None,
            element_type_filter="Wall" if i % 2 else None,
            property_filter={"material": "concrete", "thickness": 240}
            if i == 1
            else None,
            quantity_source="area_m2",
            multiplier="1.050",
            unit="m2" if i else None,
            waste_factor_pct="0",
            boq_target={"position_id": positions[0], "auto_create": False}
            if i == 1
            else None,
            is_active=i != 6,
            metadata={},
        )

    groups = (
        ("shared", None, "walls", False, {}, ours[:3], 3),
        (
            "shared",
            models["shared"],
            "of one model",
            False,
            {"element_type": "Wall"},
            [ours[1]],
            1,
        ),
        ("shared", None, "follows nothing", True, {}, [], 0),
        ("own", None, "follows walls", True, {"element_type": "Wall"}, [], 0),
    )
    for n, (project, model, name, dynamic, criteria, members, count) in enumerate(
        groups
    ):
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
    for i, ids in enumerate(
        ([ours[0], ours[1]], [ours[1], "", "loose"], [], {"a": ours[2]})
    ):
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
    schedule = await add(
        "oe_schedule_schedule",
        project_id=project,
        name="plan",
        description="",
        status="draft",
    )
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
        await add(
            "oe_documents_bim_link",
            document_id=document,
            bim_element_id=element,
            link_type="manual",
        )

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
    entry = {
        "bim_model_id": models["mine"],
        "discipline": "mep",
        "visible": False,
        "opacity": 0.5,
        "z_order": 2,
    }
    await add(
        "oe_bim_federation_version",
        federation_id=own,
        version_number=1,
        composition={
            "origin_offset": {"x": 1.5, "y": 0.0, "z": 0.0},
            "members": [entry],
        },
    )

    for number, composition in enumerate(
        ({"members": [{"a": 1}, {"a": 2}]}, {"members": []}, {}), start=1
    ):
        await add(
            "oe_bim_federation_version",
            federation_id=world.objects["federation_shared_0"],
            version_number=number,
            label="Stand Ü" if number == 1 else None,
            note=None,
            created_by=world.people["ann"] if number < 3 else None,
            composition=composition,
        )

    await seed_depth(world, add, elements, models, positions)


async def seed_depth(
    world: World,
    add: Any,
    elements: dict[str, list[str]],
    models: dict[str, str],
    positions: list[str],
) -> None:
    """What the reads of elements, coverage and federations look at."""
    ours = elements["shared"]
    own = world.projects["own"]

    async def model(name: str, **values: Any) -> str:
        row = {
            "project_id": own,
            "name": name,
            "version": "1",
            "status": "ready",
            "element_count": 3,
        }
        return await add("oe_bim_model", **{**row, "storey_count": 0, **values})

    def box(at: float, size: float = 10.0) -> dict[str, Any]:
        return {
            "min": {"x": at, "y": 0, "z": 0},
            "max": {"x": at + size, "y": size, "z": 3.5},
        }

    base = models["own"]
    second = await model(
        "Chain Ü 2", version="2", parent_model_id=base, bounding_box=box(2.5)
    )
    third = await model(
        "Chain Ü 3", version="3", parent_model_id=second, status="processing"
    )
    far = await model(
        "Far Ü",
        discipline="structure",
        bounding_box={
            "min_x": 9000,
            "min_y": 0,
            "min_z": 0,
            "max_x": 9004,
            "max_y": 4,
            "max_z": 4,
        },
    )
    flat = await model("Flat Ü", element_count=0)
    broken = await model("Broken Ü", status="Failed")
    old = await model("Old Ü", updated_at=START - timedelta(days=40))
    world.objects.update(
        {"model_second": second, "model_third": third, "model_far": far}
    )

    full = await add(
        "oe_bim_element",
        model_id=base,
        stable_id="own-full",
        element_type="IfcDuctSegment",
        name="Duct Ü",
        storey="L1",
        discipline="MEP",
        properties={
            "category": "Ducts",
            "Material": "steel",
            "family": "",
            "height": 2.5,
            "fire": True,
        },
        quantities={"area_m2": 12.5, "count": 1},
        bounding_box=box(1.0),
        metadata={"source": "seed"},
        asset_info={"manufacturer": "Müller"},
        is_tracked_asset=True,
    )
    kind = await add(
        "oe_bim_element",
        model_id=base,
        stable_id="own-type",
        element_type="IfcWall",
        properties={"Export Type to IFC": "IfcWallType", "family": "Basic"},
    )
    loose = await add(
        "oe_bim_element", model_id=second, stable_id="own-full", element_type="IfcWall"
    )
    world.objects.update(
        {"el_full": full, "el_type": kind, "el_loose": loose, "el_shared": ours[0]}
    )

    bill = await add(
        "oe_boq_boq",
        project_id=own,
        name="Bill of own Ü",
        description="",
        status="draft",
        metadata={},
    )
    lines = []
    for n, (unit, quantity, rate) in enumerate(
        (("section", "0", "0"), ("m2", "12.5", "80.00"), ("m", "3", "0"))
    ):
        lines.append(
            await add(
                "oe_boq_position",
                boq_id=bill,
                ordinal=f"1.{n}",
                description=f"Line Ü {n}",
                unit=unit,
                quantity=quantity,
                unit_rate=rate,
                total="1000.00" if n == 1 else "0",
                source="manual",
                validation_status="pending",
                sort_order=n,
                metadata={},
            )
        )
    world.objects.update({"bill_own": bill, "line_own": lines[1]})
    for element in (full, loose):
        await add(
            "oe_bim_boq_link",
            boq_position_id=lines[1],
            bim_element_id=element,
            link_type="rule_based",
            confidence="high",
            rule_id=world.objects["map_4"],
            metadata={},
        )
    for share in ("40", "62.5"):
        await add(
            "oe_progress_entry",
            project_id=own,
            boq_position_id=lines[1],
            period_label="2026-W10",
            percent_complete=Decimal(share),
        )
    wanted = await add(
        "oe_requirements_set",
        project_id=own,
        name="EIR Ü",
        source_type="manual",
        status="draft",
        created_by=world.people["lead"],
    )
    for n, ids in enumerate(([full, kind], [], [full])):
        await add(
            "oe_requirements_item",
            requirement_set_id=wanted,
            entity=f"Wall {n}",
            attribute="fire_rating",
            constraint_type="equals",
            constraint_value="F90",
            unit="",
            category="fire" if n else "",
            priority="must",
            status="open",
            source_ref="",
            notes="",
            metadata={"bim_element_ids": ids} if ids else {},
        )
    await add(
        "oe_tasks_task",
        project_id=own,
        task_type="task",
        title="Check duct Ü",
        status="open",
        priority="normal",
        is_private=False,
        due_date="2026-04-01",
        bim_element_ids=[full],
    )
    plan = await add(
        "oe_schedule_schedule",
        project_id=own,
        name="plan",
        description="",
        status="draft",
    )
    await add(
        "oe_schedule_activity",
        schedule_id=plan,
        name="install Ü",
        description="",
        wbs_code="1",
        start_date="2026-03-01",
        end_date="2026-03-09",
        duration_days=8,
        progress_pct="35.5",
        status="in_progress",
        activity_type="task",
        color="#000000",
        sort_order=0,
        bim_element_ids=[full],
    )
    world.objects["diff_shared"] = await add(
        "oe_bim_model_diff",
        old_model_id=models["shared"],
        new_model_id=models["shared"],
        diff_summary={"added": 0, "deleted": 0, "modified": 0, "unchanged": 9},
        metadata={},
    )
    await add(
        "oe_validation_report",
        project_id=own,
        target_type="bim_model",
        target_id=base,
        rule_set="bim",
        status="errors",
        total_rules=2,
        passed_count=0,
        warning_count=1,
        error_count=1,
        results=[
            {
                "element_id": full,
                "severity": "error",
                "rule_id": "bim.a",
                "message": "Höhe fehlt",
            },
            {"element_id": full, "severity": "warning", "rule_id": "bim.b"},
            {"element_id": kind, "severity": "odd", "message": "unknown severity"},
        ],
    )

    converted = await add(
        "oe_documents_document",
        project_id=own,
        name="model.ifc",
        description="",
        category="bim",
        file_size=10,
        mime_type="application/x-step",
        file_path="x/model.ifc",
        version=1,
        uploaded_by=world.people["ann"],
        tags=[],
        metadata={"source_module": "bim_hub", "source_id": base},
    )
    published = await add(
        "oe_documents_document",
        project_id=own,
        name="revision.ifc",
        description="",
        category="bim",
        file_size=11,
        mime_type="application/x-step",
        file_path="x/revision.ifc",
        version=1,
        uploaded_by=world.people["ann"],
        tags=[],
        metadata={"source_module": "bim_hub", "source_id": far},
    )
    await add(
        "oe_documents_bim_link",
        document_id=converted,
        bim_element_id=full,
        link_type="manual",
        confidence="low",
    )
    container = await add(
        "oe_cde_container", project_id=own, container_code="C-1", title="Modell"
    )
    revision = await add(
        "oe_cde_revision",
        container_id=container,
        revision_code="P02",
        revision_number=2,
        is_preliminary=True,
        file_name="revision.ifc",
        status="shared",
        document_id=published,
        metadata={},
    )

    world.objects["diff_own"] = await add(
        "oe_bim_model_diff",
        old_model_id=base,
        new_model_id=second,
        diff_summary={"added": 1, "deleted": 5, "modified": 0, "unchanged": 0},
        diff_details={"added": ["own-full"], "note": "Ü"},
        metadata={},
    )

    async def federation(name: str, members: list[tuple[str, dict[str, Any]]]) -> str:
        made = await add(
            "oe_bim_federation",
            project_id=own,
            name=name,
            origin_offset={"x": 1.0, "y": -2.5, "z": 0},
            shared_units="m",
            version_number=2,
        )
        for order, (member, values) in enumerate(members):
            row = {
                "discipline": "architecture",
                "visible": True,
                "z_order": order,
                "opacity": 1.0,
            }
            await add(
                "oe_bim_federation_model",
                federation_id=made,
                bim_model_id=member,
                **{**row, "pin_mode": "pinned", **values},
            )
        return made

    notice = {
        "revision_id": revision,
        "revision_code": "P02",
        "detected_at": "2026-01-05T10:00:00.250000+00:00",
    }
    world.objects["fed_own"] = await federation(
        "Coordination Ü",
        [
            (base, {"pin_mode": "latest"}),
            (far, {"discipline": "structure", "visible": False}),
            (flat, {"discipline": "mep"}),
            (
                second,
                {
                    "update_notice": notice,
                    "cde_container_id": container,
                    "cde_revision_id": revision,
                    "cde_revision_code": "P01",
                },
            ),
        ],
    )
    for at in (0, 1):
        await add(
            "oe_clash_run",
            project_id=own,
            federation_id=world.objects["fed_own"],
            name=f"run Ü {at}",
            model_ids=[base, second],
            clash_type="both",
            ignore_same_model=False,
            tolerance_m=0.01,
            clearance_m=0.0,
            mode="cross_discipline",
            status="completed",
            element_count=3,
            total_clashes=at,
            summary={},
            rules=[],
            spatial_grid_mm=500,
            created_by=world.people["lead"],
        )
    world.objects["fed_health"] = await federation(
        "Health Ü",
        [
            (second, {}),
            (third, {}),
            (flat, {}),
            (broken, {"discipline": "other"}),
            (old, {}),
        ],
    )


RUNS = FEDERATIONS + "{fed_own}/clash-runs"
AUTOLINK = FEDERATIONS + "{fed_own}/autolink-cde"
ASSET = ROOT + "assets/{el_full}/asset-info"
DETAILS = {"asset_info": {"manufacturer": "Müller"}}


def paged(rows: int, total: int) -> object:
    return lambda body: len(body["items"]) == rows and body["total"] == total


def listed(expected: int) -> object:
    return lambda body: len(body["items"]) == expected and body["total"] == expected


def covered(**expected: object) -> object:
    return lambda body: all(body[key] == value for key, value in expected.items())


# Only the people of the project may clean it up.
READERS = {"POST " + ROOT + "cleanup-stale/": Reader(("lead",), refused=404)}
STALE = "/api/v1/bim-hub/cleanup-stale/?project_id={own}"


def cleanup(
    name: str, query: str = "", expect: int = 200, gone: int = 0, **how
) -> Case:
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
    Case(
        "no quantity rules", MAPS, check=lambda body: body == {"items": [], "total": 0}
    ),
    Case("no groups", GROUPS + "?project_id={shared}", check=lambda body: body == []),
    Case(
        "nothing to cover",
        COVERAGE + "?project_id={shared}",
        check=lambda body: body["elements_total"] == 0,
    ),
    Case(
        "no assets",
        ASSETS + "?project_id={shared}",
        check=lambda body: body["total"] == 0,
    ),
    Case(
        "no federations",
        FEDERATIONS + "?project_id={shared}",
        check=lambda body: body == {"items": [], "total": 0},
    ),
]


def write(
    name: str, method: str, path: str, body: Any = None, expect: int = 200, **how
) -> Case:
    how.setdefault("leaves", {})
    if expect >= 400:
        how.setdefault("by", "python")
    return Case(name, path, method=method, body=body, expect=expect, **how)


def post(name: str, path: str, body: Any = None, expect: int = 201, **how) -> Case:
    return write(name, "POST", path, body, expect, **how)


FEDERATION = FEDERATIONS + "{federation_shared_0}"
BARE = FEDERATIONS + "{federation_shared_1}"
PART = FEDERATION + "/models/{model_mine}"
NEW = {
    "project_id": "{shared}",
    "name": " Koordination Ü ",
    "origin_offset": {"x": 2, "y": -1.25},
}
RULE = {"project_id": "{shared}", "name": "Wände Ü", "quantity_source": "area_m2"}
UPLOAD = {"project_id": "{shared}", "name": "Modell Ü"}
GROUP = {
    "name": " Decken Ü ",
    "is_dynamic": False,
    "element_ids": [],
    "folder": "a",
    "color": "#2979ff",
}

WRITES = [
    post("federation new", FEDERATIONS, NEW, leaves={"INSERT oe_bim_federation": 1}),
    post(
        "federation of a taken name",
        FEDERATIONS,
        {**NEW, "name": "federation ü 0"},
        409,
    ),
    post(
        "federation without a name",
        FEDERATIONS,
        {"project_id": "{shared}", "name": "  "},
        422,
    ),
    post(
        "federation, a fourth axis",
        FEDERATIONS,
        {**NEW, "origin_offset": {"w": 1}},
        422,
    ),
    post(
        "federation of no project", FEDERATIONS, {**NEW, "project_id": "{unknown}"}, 404
    ),
    post("federation as viewer", FEDERATIONS, NEW, 403, who="viewer"),
    write(
        "federation renamed",
        "PUT",
        FEDERATION,
        {"name": "Neu", "description": None},
        leaves={"UPDATE oe_bim_federation": 1},
    ),
    write("federation, nothing sent", "PUT", FEDERATION, {}),
    write(
        "federation, its own name",
        "PUT",
        FEDERATION,
        {"name": "Federation Ü 0"},
        leaves=None,
    ),
    write("federation, no name", "PUT", FEDERATION, {"name": None}, 422),
    write("no federation to change", "PUT", FEDERATIONS + "{unknown}", {}, 404),
    write(
        "federation changed from outside", "PUT", FEDERATION, {}, 404, who="stranger"
    ),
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
    write(
        "federation deleted as viewer", "DELETE", FEDERATION, expect=403, who="viewer"
    ),
    post(
        "member new",
        BARE + "/models",
        {"bim_model_id": "{model_shared}", "discipline": "mep", "opacity": 0.5},
        leaves={"INSERT oe_bim_federation_model": 1},
    ),
    post(
        "member twice", FEDERATION + "/models", {"bim_model_id": "{model_shared}"}, 409
    ),
    post(
        "member of another project",
        BARE + "/models",
        {"bim_model_id": "{model_mine}"},
        400,
    ),
    post(
        "member that is no model", BARE + "/models", {"bim_model_id": "{unknown}"}, 404
    ),
    post(
        "member too faint",
        BARE + "/models",
        {"bim_model_id": "{model_shared}", "opacity": 0},
        422,
    ),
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
    write(
        "member gone",
        "DELETE",
        PART,
        expect=204,
        leaves={"DELETE oe_bim_federation_model": 1},
    ),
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
    post(
        "version, label too long", FEDERATION + "/versions", {"label": "x" * 256}, 422
    ),
    post("version of no federation", FEDERATIONS + "{unknown}/versions", {}, 404),
    post("version saved as viewer", FEDERATION + "/versions", {}, 403, who="viewer"),
    # The saved compositions of the seed have members without an id, which Python skips.
    write(
        "restore of an odd composition",
        "POST",
        FEDERATION + "/versions/1/restore",
        leaves=None,
        by="python",
    ),
    write(
        "restore of an empty composition",
        "POST",
        FEDERATION + "/versions/3/restore",
        by="python",
        leaves=None,
    ),
    write(
        "restore of no version", "POST", FEDERATION + "/versions/99/restore", expect=404
    ),
    write(
        "member switched to itself",
        "POST",
        FEDERATION + "/models/{model_shared}/switch",
        {"target_model_id": "{model_shared}"},
    ),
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
    write(
        "member switched to another project",
        "POST",
        PART + "/switch",
        {"target_model_id": "{model_foreign}"},
        404,
    ),
    write(
        "no member to switch", "POST", BARE + "/models/{model_shared}/switch", {}, 404
    ),
    post(
        "group new",
        GROUPS + "?project_id={shared}",
        GROUP,
        leaves={"INSERT oe_bim_element_group": 1},
    ),
    post(
        "group of a taken name",
        GROUPS + "?project_id={shared}",
        {**GROUP, "name": "walls"},
        409,
    ),
    post(
        "group, a colour by name",
        GROUPS + "?project_id={shared}",
        {**GROUP, "color": "red"},
        422,
    ),
    post(
        "group of a model elsewhere",
        GROUPS + "?project_id={shared}",
        {**GROUP, "model_id": "{model_own}"},
        404,
    ),
    post(
        "group of a foreign project",
        GROUPS + "?project_id={foreign}",
        GROUP,
        404,
        who="stranger",
    ),
    post("group as viewer", GROUPS + "?project_id={shared}", GROUP, 403, who="viewer"),
    post(
        "group that follows",
        GROUPS + "?project_id={shared}",
        {"name": "dyn"},
        by="python",
        leaves=None,
    ),
    write(
        "group changed",
        "PATCH",
        GROUPS + "{group_0}",
        {
            "name": "Wände",
            "folder": " ",
            "color": "",
            "element_ids": [],
            "metadata": {"a": 1},
        },
        leaves={"UPDATE oe_bim_element_group": 1},
    ),
    write("group unchanged", "PATCH", GROUPS + "{group_0}", {"name": "walls"}),
    write("group, no name", "PATCH", GROUPS + "{group_0}", {"name": None}, 409),
    write("no group to change", "PATCH", GROUPS + "{unknown}", {}, 404),
    write(
        "group gone",
        "DELETE",
        GROUPS + "{group_0}",
        expect=204,
        leaves={"DELETE oe_bim_element_group": 1},
    ),
    write("no group to delete", "DELETE", GROUPS + "{unknown}", expect=404),
    write(
        "group deleted from outside",
        "DELETE",
        GROUPS + "{group_0}",
        expect=404,
        who="stranger",
    ),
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
    post(
        "rule of a group elsewhere",
        MAPS,
        {**RULE, "metadata": {"element_group_id": "{group_3}"}},
        422,
    ),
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
        {
            **UPLOAD,
            "status": "ready",
            "bounding_box": {"min": [0, 0], "max": [1, 2]},
            "metadata": {"b": 1, "a": 2},
        },
        leaves={"INSERT oe_bim_model": 1},
    ),
    post(
        "model in conversion",
        ROOT,
        {
            **UPLOAD,
            "metadata": {"conversion_stage": "parse", "conversion_timeout_s": 600},
        },
        leaves={"INSERT oe_bim_model": 1},
    ),
    post("model without a name", ROOT, {"project_id": "{shared}"}, 422),
    post("model of no project", ROOT, {**UPLOAD, "project_id": "{unknown}"}, 404),
    write(
        "model changed",
        "PATCH",
        ROOT + "{model_shared}",
        {
            "name": "Neu",
            "element_count": 7,
            "discipline": None,
            "metadata": {"note": "Ü"},
        },
        leaves={"UPDATE oe_bim_model": 1},
    ),
    write("model, nothing sent", "PATCH", ROOT + "{model_shared}", {}),
    write("model, no status", "PATCH", ROOT + "{model_shared}", {"status": None}, 500),
    write("no model to change", "PATCH", ROOT + "{unknown}", {}, 404),
    write(
        "model changed from outside",
        "PATCH",
        ROOT + "{model_shared}",
        {},
        404,
        who="stranger",
    ),
]
ELEMENTS = ROOT + "models/{model_own}/elements/"
FED, HEALTH = FEDERATIONS + "{fed_own}", FEDERATIONS + "{fed_health}"
DUPLICATES = ROOT + "upload-duplicates/?project_id={own}&file_name=model.ifc&file_size="
DONE = ROOT + "projects/{own}/completeness/"
MOMENTS = {
    FED + "/context": "captured_at",
    FED + "/snapshot": "captured_at",
    HEALTH + "/snapshot": "captured_at",
}
MOMENTS[ASSET] = "updated_at"
MOMENTS |= {
    FEDERATIONS + name + part: "captured_at"
    for name in ("{federation_shared_0}/", "{federation_shared_1}/")
    for part in ("context", "snapshot")
}


def mine(name: str, path: str, expect: int = 200, **how) -> Case:
    how.setdefault("who", "lead")
    if expect >= 400:
        how.setdefault("by", "python")
    return Case(name, path, expect=expect, **how)


def outside(name: str, path: str) -> Case:
    return mine(name, path, 404, who="stranger")


def reads(name: str, path: str, **how) -> list[Case]:
    """A read with its record of nobody and with a caller from outside."""
    missing = re.sub(
        r"\{(model_own|fed_own|fed_health|el_full|diff_own|own)\}", "{unknown}", path
    )
    return [
        mine(name, path, **how),
        mine(f"{name}, no record", missing, 404),
        outside(f"{name}, from outside", path),
    ]


def by_ids(name: str, ids: Any, count: int, **how) -> Case:
    how.setdefault("who", "lead")
    check = (
        (lambda body: len(body["items"]) == count and body["total"] == count)
        if count >= 0
        else None
    )
    return post(
        name, ELEMENTS + "by-ids/", {"element_ids": ids}, 200, check=check, **how
    )


DEPTH = [
    *reads("elements", ELEMENTS, check=paged(7, 7)),
    mine("elements page", ELEMENTS + "?offset=1&limit=1", check=paged(1, 7)),
    mine("elements of a storey", ELEMENTS + "?storey=L1", check=paged(1, 1)),
    mine(
        "elements of a kind and discipline",
        ELEMENTS + "?element_type=IfcWall&discipline=MEP",
        check=paged(0, 0),
    ),
    mine("elements, skeleton", ELEMENTS + "?skeleton=true", check=paged(7, 7)),
    mine(
        "elements, skeleton with properties",
        ELEMENTS + "?skeleton=true&include_properties=true",
        check=paged(7, 7),
    ),
    mine("elements, limit of nothing", ELEMENTS + "?limit=0", 422),
    mine("elements of no group", ELEMENTS + "?group_id={unknown}", 404),
    Case(
        "elements with everything",
        ROOT + "models/{model_shared}/elements/?element_type=Wall",
        check=paged(2, 2),
    ),
    Case(
        "elements of a group",
        ROOT + "models/{model_shared}/elements/?group_id={group_0}",
        check=paged(3, 3),
    ),
    Case(
        "elements of an empty group",
        ROOT + "models/{model_shared}/elements/?group_id={group_2}",
        check=paged(0, 0),
    ),
    *reads(
        "element",
        ROOT + "elements/{el_full}",
        check=lambda body: len(body["boq_links"]) == 1,
    ),
    *reads(
        "element context",
        ROOT + "elements/{el_full}/context",
        check=lambda body: (
            body["validation_status"] == "error" and len(body["linked_documents"]) == 1
        ),
    ),
    mine(
        "element of a family type",
        ROOT + "elements/{el_type}/context",
        check=lambda body: (
            body["is_type_definition"] and body["validation_status"] == "pass"
        ),
    ),
    mine(
        "element with tasks and requirements",
        ROOT + "elements/{el_full}/context",
        check=lambda body: (
            len(body["linked_requirements"]) == 2 and body["current_pct"] == 62.5
        ),
    ),
    by_ids("elements by ids", ["{el_full}", "own-type", "nothing"], 2),
    by_ids("elements by ids of another model", ["{el_loose}"], 0),
    by_ids("elements by no ids", [], 0),
    by_ids("elements by too many ids", ["x"] * 101, 0),
    post(
        "elements by a number",
        ELEMENTS + "by-ids/",
        {"element_ids": 5},
        500,
        who="lead",
    ),
    post(
        "elements by ids from outside",
        ELEMENTS + "by-ids/",
        {"element_ids": []},
        404,
        who="stranger",
    ),
    *reads("links of a model", ROOT + "models/{model_own}/boq-links/", check=listed(1)),
    Case("links of a model of three lines", ROOT + "models/{model_shared}/boq-links/"),
    *reads(
        "unlinked",
        ROOT + "models/{model_own}/unlinked-elements/",
        check=lambda body: len(body["element_ids"]) == 6,
    ),
    # The project is in the path, so the server itself refuses, in Python's words.
    mine("completeness", DONE, check=lambda body: body["positions"]["total"] == 2),
    Case(
        "completeness, no record",
        DONE.replace("{own}", "{unknown}"),
        expect=404,
        who="lead",
    ),
    Case("completeness, from outside", DONE, expect=404, who="stranger"),
    mine(
        "completeness of one model",
        DONE + "?model_id={model_second}&boq_id={bill_own}&limit=1",
    ),
    mine("completeness of another bill", DONE + "?boq_id={unknown}"),
    mine("completeness, limit too large", DONE + "?limit=2001", 422),
    Case("completeness of shared", ROOT + "projects/{shared}/completeness/"),
    mine(
        "uploaded before", DUPLICATES + "10", check=lambda body: len(body["items"]) == 1
    ),
    mine(
        "not uploaded before", DUPLICATES + "11", check=lambda body: body["items"] == []
    ),
    mine("upload of a negative size", DUPLICATES + "-1", 422),
    mine(
        "upload without a size",
        ROOT + "upload-duplicates/?project_id={own}&file_name=a",
        422,
    ),
    mine(
        "upload in no project",
        ROOT + "upload-duplicates/?project_id={unknown}&file_name=a&file_size=1",
        404,
    ),
    outside("upload from outside", DUPLICATES + "10"),
    *reads(
        "rule offer",
        ROOT + "models/{model_own}/quantity-rule-offer/",
        check=lambda body: body["boqs"] == [],
    ),
    mine(
        "rule offer of a newer version",
        ROOT + "models/{model_second}/quantity-rule-offer/",
        check=lambda body: body["rule_count"] == 1,
    ),
    mine(
        "rule offer of a model in conversion",
        ROOT + "models/{model_third}/quantity-rule-offer/",
    ),
    *reads(
        "schema",
        ROOT + "models/{model_own}/schema/",
        check=lambda body: body["element_count"] == 7,
    ),
    Case("schema without properties", ROOT + "models/{model_shared}/schema/"),
    *reads("difference", ROOT + "diffs/{diff_own}"),
    *reads(
        "type tree",
        HEALTH + "/type-tree",
        check=lambda body: body["total_elements"] == 1,
    ),
    mine(
        "type tree of two classes",
        FED + "/type-tree",
        check=lambda body: len(body["classes"]) == 5,
    ),
    Case(
        "type tree of nothing",
        BARE + "/type-tree",
        check=lambda body: body["classes"] == [],
    ),
    *reads(
        "health",
        HEALTH + "/health",
        check=lambda body: (
            body["stale_count"] == 1
            and body["failed_count"] == 1
            and body["empty_count"] == 1
        ),
    ),
    Case(
        "health of nothing",
        BARE + "/health",
        check=lambda body: body["overall_state"] == "no_members",
    ),
    mine("health of the coordination", FED + "/health"),
    *reads(
        "snapshot", HEALTH + "/snapshot", check=lambda body: body["member_count"] == 5
    ),
    mine(
        "snapshot of the coordination",
        FED + "/snapshot",
        check=lambda body: body["member_count"] == 4,
    ),
    Case(
        "snapshot of nothing",
        BARE + "/snapshot",
        check=lambda body: body["members"] == [],
    ),
    *reads("seen", FED + "/context", check=lambda body: len(body["models"]) == 3),
    Case("seen in nothing", BARE + "/context", check=lambda body: body["models"] == []),
    *reads("fit", FED + "/alignment", check=lambda body: body["state"] == "warning"),
    Case(
        "fit of nothing",
        BARE + "/alignment",
        check=lambda body: body["state"] == "unknown",
    ),
    *reads("checks", FED + "/validation", check=lambda body: not body["passed"]),
    mine("checks with a long patience", FED + "/validation?stale_pin_days=100000"),
    mine("checks with none", FED + "/validation?stale_pin_days=0"),
    mine("checks, patience in words", FED + "/validation?stale_pin_days=x", 422),
    Case(
        "checks of nothing",
        BARE + "/validation",
        check=lambda body: body["findings"][0]["element_ref"] is None,
    ),
    *reads("newer", FED + "/updates", check=lambda body: len(body["updates"]) == 2),
    Case("nothing newer", BARE + "/updates", check=lambda body: body["updates"] == []),
    Case("saved version", FEDERATIONS + "{federation_mine}/versions/1"),
    Case(
        "saved version from outside",
        FEDERATIONS + "{federation_mine}/versions/1",
        who="stranger",
        expect=404,
        by="python",
    ),
    Case(
        "saved version of shared",
        FEDERATION + "/versions/1",
        check=lambda body: body["member_count"] == 2,
    ),
    Case(
        "saved version that is empty",
        FEDERATION + "/versions/3",
        check=lambda body: body["composition"] == {},
    ),
    Case("no such version", FEDERATION + "/versions/9", expect=404, by="python"),
    Case("version in words", FEDERATION + "/versions/x", expect=400, by="python"),
]
WORKSPACE = [
    *reads("clash runs", RUNS, check=paged(2, 2)),
    mine("clash runs page", RUNS + "?offset=1&limit=1", check=paged(1, 2)),
    mine("clash runs, no page", RUNS + "?limit=0", 422),
    write(
        "file members from the CDE",
        "POST",
        AUTOLINK,
        who="lead",
        leaves={"UPDATE oe_bim_federation_model": 1},
        check=lambda body: body["linked"] == 1,
    ),
    write(
        "file members, none in the CDE",
        "POST",
        FEDERATIONS + "{fed_health}/autolink-cde",
        who="lead",
        check=lambda body: body["linked"] == 0,
    ),
    write("file members from outside", "POST", AUTOLINK, expect=404, who="stranger"),
    write("file members as viewer", "POST", AUTOLINK, expect=403, who="viewer"),
    write(
        "file members of no federation",
        "POST",
        FEDERATIONS + "{unknown}/autolink-cde",
        expect=404,
        who="lead",
    ),
    write(
        "asset details",
        "PATCH",
        ASSET,
        {
            "asset_info": {"serial_number": "SN-9", "asset_tag": "", "site": "Ü"},
            "is_tracked_asset": False,
        },
        who="lead",
        leaves={"UPDATE oe_bim_element": 1},
        check=lambda body: "manufacturer" not in body["asset_info"],
    ),
    write("asset details unchanged", "PATCH", ASSET, DETAILS, who="lead"),
    write("asset details, none", "PATCH", ASSET, {}, 422, who="lead"),
    write("asset details from outside", "PATCH", ASSET, DETAILS, 404, who="stranger"),
    write("asset details as viewer", "PATCH", ASSET, DETAILS, 403, who="viewer"),
    write(
        "asset details of no element",
        "PATCH",
        ROOT + "assets/{unknown}/asset-info",
        DETAILS,
        404,
        who="lead",
    ),
]
CASES = [
    Case("links of a line", LINKS + "?boq_position_id={wall}", check=listed(2)),
    Case(
        "links of a line without any",
        LINKS + "?boq_position_id={bare}",
        check=listed(0),
    ),
    Case(
        "links of no line",
        LINKS + "?boq_position_id={unknown}",
        expect=404,
        by="python",
    ),
    Case("links without a line", LINKS, expect=422, by="python"),
    Case(
        "links of a foreign line",
        LINKS + "?boq_position_id={wall}",
        who="stranger",
        expect=404,
        by="python",
    ),
    Case("quantity rules", MAPS),
    Case("quantity rules of nobody's project", MAPS, who="stranger"),
    Case(
        "quantity rules, administrator",
        MAPS,
        who="admin",
        check=lambda body: body["total"] == 7,
    ),
    Case(
        "quantity rules page",
        MAPS + "?offset=1&limit=2",
        check=lambda body: len(body["items"]) == 2,
    ),
    Case(
        "quantity rules past the end",
        MAPS + "?offset=100",
        check=lambda body: body["items"] == [],
    ),
    Case(
        "quantity rules, limit of nothing", MAPS + "?limit=0", expect=422, by="python"
    ),
    Case(
        "quantity rules, limit too large", MAPS + "?limit=501", expect=422, by="python"
    ),
    Case("quantity rules, bad offset", MAPS + "?offset=-1", expect=422, by="python"),
    Case("groups", GROUPS + "?project_id={shared}", check=lambda body: len(body) == 3),
    Case(
        "groups of a model",
        GROUPS + "?project_id={shared}&model_id={model_shared}",
        check=lambda body: len(body) == 3,
    ),
    Case(
        "groups of another model",
        GROUPS + "?project_id={shared}&model_id={unknown}",
        check=lambda body: len(body) == 2,
    ),
    Case(
        "groups of an empty project",
        GROUPS + "?project_id={company}",
        who="lead",
        check=lambda body: body == [],
    ),
    Case(
        "groups that follow a filter",
        GROUPS + "?project_id={own}",
        who="lead",
        by="python",
    ),
    Case(
        "groups of a foreign project",
        GROUPS + "?project_id={foreign}",
        who="stranger",
        expect=404,
        by="python",
    ),
    Case(
        "groups of no project",
        GROUPS + "?project_id={unknown}",
        expect=404,
        by="python",
    ),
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
    Case(
        "coverage by tasks",
        COVERAGE + "?project_id={shared}",
        check=lambda body: body["elements_with_tasks"] >= 3,
    ),
    Case(
        "coverage of my project",
        COVERAGE + "?project_id={mine}",
        check=covered(elements_linked_to_boq=0),
    ),
    Case(
        "coverage of an empty project",
        COVERAGE + "?project_id={company}",
        who="lead",
        check=covered(elements_total=0),
    ),
    Case(
        "coverage of a foreign project",
        COVERAGE + "?project_id={foreign}",
        who="stranger",
        expect=404,
        by="python",
    ),
    Case(
        "coverage of no project",
        COVERAGE + "?project_id={unknown}",
        expect=404,
        by="python",
    ),
    Case("coverage without a project", COVERAGE, expect=422, by="python"),
    Case("federations", FEDERATIONS + "?project_id={shared}", check=listed(2)),
    Case("federations page", FEDERATIONS + "?project_id={shared}&offset=1&limit=1"),
    Case(
        "federations of an empty project",
        FEDERATIONS + "?project_id={company}",
        who="lead",
        check=listed(0),
    ),
    Case(
        "federations of a foreign project",
        FEDERATIONS + "?project_id={foreign}",
        who="stranger",
        expect=404,
        by="python",
    ),
    Case(
        "federations, limit too large",
        FEDERATIONS + "?project_id={shared}&limit=501",
        expect=422,
        by="python",
    ),
    Case(
        "federation",
        FEDERATIONS + "{federation_shared_0}",
        check=lambda body: len(body["members"]) == 2,
    ),
    Case(
        "federation without members",
        FEDERATIONS + "{federation_shared_1}",
        check=lambda body: body["members"] == [],
    ),
    Case(
        "foreign federation",
        FEDERATIONS + "{federation_foreign_2}",
        who="stranger",
        expect=404,
        by="python",
    ),
    Case("no such federation", FEDERATIONS + "{unknown}", expect=404, by="python"),
    Case(
        "federation, no sign-in",
        FEDERATIONS + "{federation_shared_0}",
        who=None,
        expect=401,
    ),
    Case("versions", FEDERATIONS + "{federation_shared_0}/versions", check=paged(3, 3)),
    Case(
        "versions page",
        FEDERATIONS + "{federation_shared_0}/versions?offset=1&limit=1",
        check=paged(1, 3),
    ),
    Case(
        "versions of a federation without any",
        FEDERATIONS + "{federation_shared_1}/versions",
        check=paged(0, 0),
    ),
    Case(
        "versions of a foreign federation",
        FEDERATIONS + "{federation_foreign_2}/versions",
        who="stranger",
        expect=404,
        by="python",
    ),
    Case(
        "versions of no federation",
        FEDERATIONS + "{unknown}/versions",
        expect=404,
        by="python",
    ),
    Case(
        "versions, limit too large",
        FEDERATIONS + "{federation_shared_0}/versions?limit=501",
        expect=422,
        by="python",
    ),
    Case("assets", ASSETS + "?project_id={shared}", check=paged(4, 4)),
    Case(
        "assets page",
        ASSETS + "?project_id={shared}&offset=1&limit=2",
        check=paged(2, 4),
    ),
    Case(
        "assets past the end",
        ASSETS + "?project_id={shared}&offset=50",
        check=paged(0, 4),
    ),
    Case(
        "assets of a kind",
        ASSETS + "?project_id={shared}&element_type=Pump",
        check=paged(2, 2),
    ),
    Case(
        "assets of an empty kind",
        ASSETS + "?project_id={shared}&element_type=",
        check=paged(0, 0),
    ),
    Case(
        "assets in use",
        ASSETS + "?project_id={shared}&operational_status=active",
        check=paged(1, 1),
    ),
    Case(
        "assets by maker",
        ASSETS + "?project_id={shared}&search=%20M%C3%9CLL%20",
        check=paged(1, 1),
    ),
    Case(
        "assets by number",
        ASSETS + "?project_id={shared}&search=sn-1",
        check=paged(1, 1),
    ),
    Case(
        "assets by tag", ASSETS + "?project_id={shared}&search=at_7", check=paged(1, 1)
    ),
    Case(
        "assets by any sign",
        ASSETS + "?project_id={shared}&search=%25",
        check=paged(4, 4),
    ),
    Case(
        "assets by blanks",
        ASSETS + "?project_id={shared}&search=%20",
        check=paged(4, 4),
    ),
    Case(
        "assets by nothing",
        ASSETS + "?project_id={shared}&search=",
        expect=422,
        by="python",
    ),
    Case(
        "assets, limit too large",
        ASSETS + "?project_id={shared}&limit=501",
        expect=422,
        by="python",
    ),
    Case(
        "assets of an empty project",
        ASSETS + "?project_id={company}",
        who="lead",
        check=paged(0, 0),
    ),
    Case(
        "assets of a foreign project",
        ASSETS + "?project_id={foreign}",
        who="stranger",
        expect=404,
        by="python",
    ),
    Case(
        "assets of no project",
        ASSETS + "?project_id={unknown}",
        expect=404,
        by="python",
    ),
    Case("assets without a project", ASSETS, expect=422, by="python"),
    Case("assets, no sign-in", ASSETS + "?project_id={shared}", who=None, expect=401),
    Case(
        "coverage, no sign-in", COVERAGE + "?project_id={shared}", who=None, expect=401
    ),
    *CLEANUPS,
    *WRITES,
    *DEPTH,
    *WORKSPACE,
]


#: Blobs of the shared model in the storage Python reads: an original upload, geometry and an artifact.
BLOBS = (
    ("original.ifc", 3_000_000),
    ("geometry.GLB", 1_500_000),
    ("tiles/0.bin", 7_000),
)


BEFORE: dict = {}


def blob_folder(world: World, project: str) -> Path:
    base = get_storage_backend().base_dir
    return (
        base
        / "bim"
        / str(world.projects[project])
        / str(world.objects[f"model_{project}"])
    )


#: Elements with values of every kind a filter reads.
SMART = (
    (
        "IfcWall",
        "Wand Ü 1",
        "EG",
        "ARC",
        {
            "Material": "Concrete C30",
            "fire_rating": "F90",
            "phase created": "New",
            "[Type] Mark": "W-1",
            "load_bearing": True,
            "mark_no": 330,
            "layers": [1, 2],
            "classification": {"din276": "330", "nrm": ""},
            "category": "Walls",
        },
        {"Area": 12.5, "Volume": 3, "length_m": 5, "Custom Q": "7"},
    ),
    (
        "IfcWall",
        "Wand 2",
        "EG",
        "ARC",
        {
            "Material": "brick",
            "mark_no": "330",
            "fire_rating": "",
            "classification": {"din276": "340"},
        },
        {"area_m2": 30, "area": 1},
    ),
    (
        "IfcSlab",
        "Decke",
        "OG1",
        None,
        {"Material": None, "load_bearing": False, "mark_no": 1},
        {"area_m2": "n/a"},
    ),
    (None, None, None, None, {}, {}),
)


async def smart_model(world: World) -> None:
    labels = {
        "column_labels": {
            "fire_rating": "Fire Rating",
            "phase created": "Phase Created",
        }
    }
    model = await world.fill(
        "oe_bim_model",
        project_id=world.projects["mine"],
        name="Smart",
        version="1",
        status="ready",
        element_count=len(SMART),
        storey_count=2,
        model_format="Revit",
        metadata=json.dumps(labels),
        created_at=START,
        updated_at=START,
    )
    world.objects["model_smart"] = model
    for i, (kind, name, storey, discipline, properties, quantities) in enumerate(SMART):
        moment = START + timedelta(seconds=i)
        world.objects[f"smart_{i}"] = await world.fill(
            "oe_bim_element",
            model_id=model,
            stable_id=f"smart-{i}",
            element_type=kind,
            name=name,
            storey=storey,
            discipline=discipline,
            properties=json.dumps(properties, ensure_ascii=False),
            quantities=json.dumps(quantities),
            created_at=moment,
            updated_at=moment,
        )


async def arrive(world: World) -> None:
    await smart_model(world)
    folder = blob_folder(world, "shared")
    for name, size in BLOBS:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"x" * size)
    model = world.objects["model_shared"]
    BEFORE.update(
        await world.db.fetchrow(
            "SELECT model_format, metadata::text FROM oe_bim_model WHERE id = $1", model
        )
    )
    await world.db.execute(
        "UPDATE oe_bim_model SET model_format = 'ifc', metadata = $2::text::json WHERE id = $1",
        model,
        json.dumps({"error_code": "converter_required", "note": "ü"}),
    )


async def leave(world: World) -> None:
    smart = world.objects["model_smart"]
    await world.db.execute("DELETE FROM oe_bim_element WHERE model_id = $1", smart)
    await world.db.execute("DELETE FROM oe_bim_model WHERE id = $1", smart)
    shutil.rmtree(blob_folder(world, "shared"), ignore_errors=True)
    await world.db.execute(
        "UPDATE oe_bim_model SET model_format = $2, metadata = $3::text::json WHERE id = $1",
        world.objects["model_shared"],
        BEFORE["model_format"],
        BEFORE["metadata"],
    )


def of_project(project: str, extra: str = "") -> str:
    return f"{ROOT}?project_id={{{project}}}{extra}"


CASES += [
    Case("models", of_project("shared")),
    Case("models of another", of_project("mine")),
    Case("models, a page behind the last", of_project("shared", "&offset=50&limit=10")),
    Case(
        "models, too many", of_project("shared", "&limit=201"), expect=422, by="python"
    ),
    Case(
        "models of another project",
        of_project("foreign"),
        who="stranger",
        expect=404,
        by="python",
    ),
    Case("models, no sign-in", of_project("shared"), who=None, expect=401),
    Case("model with its files", ROOT + "{model_shared}"),
    Case("model without files", ROOT + "{model_mine}"),
    Case(
        "model of another project",
        ROOT + "{model_foreign}",
        who="stranger",
        expect=404,
        by="python",
    ),
    Case(
        "no model",
        ROOT + "00000000-0000-4000-8000-000000000000",
        expect=404,
        by="python",
    ),
]

PREVIEW = ROOT + "smart-views/preview"
CATALOG = ROOT + "smart-views/properties?model_id="


def matching(name: str, rule: dict, count: int | None = None, **body) -> Case:
    sent = {"model_id": "{model_smart}", "rule_tree": rule} | body
    check = None if count is None else (lambda found: found["matched_count"] == count)
    return post(name, PREVIEW, sent, 200, check=check)


def leaf(field: str, op: str, value: Any = None) -> dict:
    return {"field": field, "op": op, "value": value}


def criteria(name: str, sent: dict, count: int | None = None) -> Case:
    check = None if count is None else (lambda found: found["matched_count"] == count)
    return post(
        name,
        PREVIEW,
        {"model_id": "{model_smart}", "filter_criteria": sent},
        200,
        check=check,
    )


CASES += [
    Case("fields of the shared model", CATALOG + "{model_shared}"),
    post("preview of the shared model", PREVIEW, {"model_id": "{model_shared}"}, 200),
    Case(
        "fields of a model",
        CATALOG + "{model_smart}",
        check=lambda body: body["element_count"] == 4,
    ),
    Case("fields of a model without properties", CATALOG + "{model_mine}"),
    Case(
        "fields of another project",
        CATALOG + "{model_foreign}",
        who="stranger",
        expect=404,
        by="python",
    ),
    Case(
        "fields of no model",
        CATALOG + "00000000-0000-4000-8000-000000000000",
        expect=404,
        by="python",
    ),
    Case(
        "fields without a model",
        ROOT + "smart-views/properties",
        expect=422,
        by="python",
    ),
    Case("fields, no sign-in", CATALOG + "{model_smart}", who=None, expect=401),
    matching("preview of everything", {}, 4),
    matching("preview of one leaf", leaf("element_type", "=", "ifcwall"), 2),
    matching("preview not equal", leaf("element_type", "!=", "IfcWall"), 2),
    matching("preview by number", leaf("properties.mark_no", "=", "330.0"), 2),
    matching("preview in a list", leaf("properties.mark_no", "in", [330]), 2),
    matching("preview not in a list", leaf("storey", "not_in", ["EG", None]), 1),
    matching(
        "preview contains", leaf("properties.material", "contains", "CONCRETE"), 1
    ),
    matching("preview starts with", leaf("name", "starts_with", "wand"), 2),
    matching("preview ends with", leaf("name", "ends_with", "ü 1"), 1),
    matching("preview of a type parameter", leaf("properties.mark", "=", "w-1"), 1),
    matching("preview of a category", leaf("category", "=", "walls"), 1),
    matching("preview of a class", leaf("identity.din276", ">=", 330), 2),
    matching(
        "preview of an area between", leaf("geometry.area_m2", "between", [40, 10]), 2
    ),
    matching("preview of a truth", leaf("properties.load_bearing", "=", True), 1),
    matching("preview of the empty", leaf("properties.Material", "is_empty"), 2),
    matching("preview of the filled", leaf("quantities.custom q", "is_not_empty"), 1),
    matching("preview less than", leaf("geometry.volume_m3", "<", "4"), 1),
    matching("preview of an id", leaf("id", "=", "{smart_2}"), 1),
    matching(
        "preview of groups",
        {
            "op": "AND",
            "rules": [
                leaf("storey", "=", "EG"),
                {
                    "op": "OR",
                    "rules": [
                        leaf("properties.fire_rating", "=", "F90"),
                        leaf("discipline", "=", "x"),
                    ],
                },
            ],
        },
        1,
    ),
    matching("preview of an empty choice", {"op": "OR", "rules": []}, 0),
    matching(
        "preview with a sample of one", leaf("storey", "=", "EG"), 2, sample_limit=1
    ),
    matching("preview with no sample", leaf("storey", "=", "EG"), 2, sample_limit=0),
    criteria(
        "preview of saved criteria",
        {"element_type": ["IfcWall"], "storey": "eg", "name_contains": "Wand"},
        2,
    ),
    criteria(
        "preview of saved properties",
        {"category": "Walls", "property_filter": {"fire_rating": "f90"}},
        1,
    ),
    criteria(
        "preview of criteria that are a tree",
        {"op": "OR", "rules": [leaf("storey", "=", "OG1")]},
        1,
    ),
    criteria(
        "preview of criteria with a tree", {"rule_tree": leaf("storey", "=", "OG1")}, 1
    ),
    criteria("preview of empty criteria", {}, 4),
    post(
        "preview of a project",
        PREVIEW,
        {"project_id": "{mine}", "rule_tree": leaf("storey", "=", "OG1")},
        200,
    ),
    post(
        "preview of another project",
        PREVIEW,
        {"project_id": "{foreign}"},
        404,
        who="stranger",
    ),
    post(
        "preview of another model",
        PREVIEW,
        {"model_id": "{model_foreign}"},
        404,
        who="stranger",
    ),
    post("preview of nothing", PREVIEW, {}, 400),
    post(
        "preview of an unknown field",
        PREVIEW,
        {"model_id": "{model_smart}", "rule_tree": leaf("x", "=", 1)},
        400,
    ),
    post(
        "preview, too large a sample",
        PREVIEW,
        {"model_id": "{model_smart}", "sample_limit": 201},
        422,
    ),
    post(
        "preview with a field too many",
        PREVIEW,
        {"model_id": "{model_smart}", "x": 1},
        422,
    ),
    post(
        "preview, no sign-in",
        PREVIEW,
        {"model_id": "{model_smart}"},
        401,
        who=None,
        by="rust",
    ),
]
