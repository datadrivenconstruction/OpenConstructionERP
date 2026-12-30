"""Dashboards: the registers of data snapshots and saved presets."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, Reader, World

TABLES = ["oe_dashboards_source_file", "oe_dashboards_snapshot", "oe_dashboards_preset"]
ROOT = "/api/v1/dashboards"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)

SNAPSHOT = "7c5e0000-0000-4000-800e-000000000001"
BENS_SNAPSHOT = "7c5e0000-0000-4000-800e-000000000002"
PRESET = "7c5e0000-0000-4000-800e-000000000101"
BENS_PRIVATE = "7c5e0000-0000-4000-800e-000000000102"
BENS_SHARED = "7c5e0000-0000-4000-800e-000000000103"
FROM_BEN = "7c5e0000-0000-4000-800e-000000000104"


async def seed(world: World) -> None:
    ann, ben = world.people["ann"], world.people["ben"]
    shared, own = world.projects["shared"], world.projects["own"]
    # A tenant is the user who made the row, so ben's rows must stay out of ann's lists.
    rows = [
        (SNAPSHOT, ann, "Baseline", 0, {"walls": 3, "doors": 0}, None, [{"name": "a.rvt"}, {"name": "b.ifc"}]),
        (BENS_SNAPSHOT, ben, "Of somebody else", 1, {}, None, []),
        ("7c5e0000-0000-4000-800e-000000000003", ann, "Zweite Fassung ä", 2, {}, SNAPSHOT, []),
        ("7c5e0000-0000-4000-800e-000000000004", ann, "Third", 3, {"x": 12}, None, []),
    ]
    for snapshot, person, label, at, stats, parent, files in rows:
        await world.add(
            "oe_dashboards_snapshot",
            id=snapshot,
            project_id=shared,
            tenant_id=person,
            label=label,
            parquet_dir=f"snapshots/{snapshot}",
            total_entities=10 * at,
            total_categories=at,
            summary_stats=json.dumps(stats),
            source_files_json=json.dumps(files),
            parent_snapshot_id=parent,
            created_by_user_id=person,
            created_at=START + timedelta(minutes=at, microseconds=at * 1500),
        )
    for at, (name, size) in enumerate((("b.ifc", 0), ("a.rvt", 2_000_000_000))):
        await world.add(
            "oe_dashboards_source_file",
            snapshot_id=SNAPSHOT,
            original_name=name,
            format=name.split(".")[1],
            discipline=None if at else "architecture",
            entity_count=at * 7,
            bytes_size=size,
            converter_notes=json.dumps({"warnings": ["one"]} if at else {}),
            created_at=START + timedelta(minutes=at),
        )
    presets = [
        (PRESET, ann, ann, shared, "preset", False),
        (BENS_PRIVATE, ben, ben, shared, "preset", False),
        (BENS_SHARED, ben, ben, shared, "collection", True),
        # Ann's tenant, ben's row: only a shared collection shows.
        (FROM_BEN, ann, ben, shared, "collection", True),
        ("7c5e0000-0000-4000-800e-000000000105", ann, ben, shared, "preset", True),
        ("7c5e0000-0000-4000-800e-000000000106", ann, ben, shared, "collection", False),
        ("7c5e0000-0000-4000-800e-000000000107", ann, ann, None, "preset", False),
        ("7c5e0000-0000-4000-800e-000000000108", ann, ann, own, "collection", False),
    ]
    for at, (preset, tenant, owner, project, kind, is_shared) in enumerate(presets):
        await world.add(
            "oe_dashboards_preset",
            id=preset,
            tenant_id=tenant,
            owner_id=owner,
            project_id=project,
            name=f"Preset {at}",
            description=None if at % 2 else "Übersicht",
            kind=kind,
            config_json=json.dumps({"charts": [at], "title": "Kosten"}),
            shared_with_project=is_shared,
            sync_status="stale" if at == 0 else "synced",
            last_sync_check_at=START if at == 0 else None,
            created_at=START + timedelta(minutes=at),
            updated_at=START,
        )


SNAPSHOTS = f"{ROOT}/projects/{{shared}}/snapshots"
TIMELINE = f"{ROOT}/snapshots/timeline?project_id={{shared}}"
ONE = f"{ROOT}/snapshots/{SNAPSHOT}"
PRESETS = f"{ROOT}/presets"

QUERY = {f"{ROOT}/snapshots/timeline": "?project_id={shared}"}
BASE = {
    f"{ROOT}/snapshots/{{snapshot_id}}": ONE,
    f"{ROOT}/presets/{{preset_id}}": f"{PRESETS}/{PRESET}",
}
# Only the tenant that made a row reads it, whatever their role.
READERS = {path: Reader(who=("ann",), refused=404, admin=False) for path in BASE}

CASES = [
    Case("snapshots", SNAPSHOTS, check=lambda body: body["total"] == 3),
    Case("snapshots, a page", f"{SNAPSHOTS}?limit=1&offset=1", check=lambda body: len(body["items"]) == 1),
    Case("snapshots past the end", f"{SNAPSHOTS}?offset=50"),
    Case("snapshots, limit too high", f"{SNAPSHOTS}?limit=501", expect=422, by="python"),
    Case("snapshots, limit no number", f"{SNAPSHOTS}?limit=x", expect=422, by="python"),
    Case("snapshots of somebody else", SNAPSHOTS, who="ben", check=lambda body: body["total"] == 1),
    Case("timeline", TIMELINE, check=lambda body: len(body["items"]) == 3 and body["next_before"] is None),
    Case("timeline, a full page", f"{TIMELINE}&limit=3", check=lambda body: body["next_before"] is not None),
    Case("timeline, one", f"{TIMELINE}&limit=1", check=lambda body: body["items"][0]["label"] == "Third"),
    Case("timeline with a cursor", f"{TIMELINE}&before=2026-03-04T05:08:00Z", by="python"),
    Case("timeline, limit too high", f"{TIMELINE}&limit=201", expect=422, by="python"),
    Case("snapshot", ONE, check=lambda body: [f["original_name"] for f in body["source_files"]] == ["b.ifc", "a.rvt"]),
    Case("snapshot without files", f"{ROOT}/snapshots/7c5e0000-0000-4000-800e-000000000003"),
    Case("snapshot of somebody else", f"{ROOT}/snapshots/{BENS_SNAPSHOT}", expect=404, by="python"),
    Case("unknown snapshot", f"{ROOT}/snapshots/{PRESET}", expect=404, by="python"),
    Case("presets", PRESETS, check=lambda body: body["total"] == 4),
    Case("presets of a project", f"{PRESETS}?project_id={{shared}}", check=lambda body: body["total"] == 3),
    Case("presets of another project", f"{PRESETS}?project_id={{own}}", check=lambda body: body["total"] == 2),
    Case("presets, collections", f"{PRESETS}?kind=collection"),
    Case("presets, a page", f"{PRESETS}?limit=2&offset=1"),
    Case("presets, unknown kind", f"{PRESETS}?kind=other", expect=422, by="python"),
    Case("presets of somebody else", PRESETS, who="ben", check=lambda body: body["total"] == 2),
    Case("preset", f"{PRESETS}/{PRESET}"),
    Case("shared collection of another owner", f"{PRESETS}/{FROM_BEN}"),
    Case("preset of another tenant", f"{PRESETS}/{BENS_PRIVATE}", expect=404, by="python"),
    Case("collection of another tenant", f"{PRESETS}/{BENS_SHARED}", expect=404, by="python"),
    Case("private row of another owner", f"{PRESETS}/7c5e0000-0000-4000-800e-000000000106", expect=404, by="python"),
]
EMPTY = [
    Case("no snapshots", SNAPSHOTS, check=lambda body: body == {"total": 0, "items": []}),
    Case("no presets", PRESETS, check=lambda body: body == {"total": 0, "items": []}),
]
