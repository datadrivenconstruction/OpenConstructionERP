"""Close-out: the dossier checklist of a package and the delivery targets of a project."""

import json
from datetime import UTC, datetime, timedelta

from kit import UNKNOWN, Case, World

TABLES = ["oe_closeout_package", "oe_integrations_webhook", "oe_integrations_config"]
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
        (1, "oe_integrations_webhook", {"name": "Bauherr", "url": "https://example.test/a", "user_id": ben}),
        (2, "oe_integrations_webhook", {"name": "Aus", "url": "https://example.test/b", "is_active": False}),
        (3, "oe_integrations_config", {"name": "Baustelle", "integration_type": "teams"}),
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


def config(label: str, record: str, expect: int = 200, **how) -> Case:
    return Case(f"config, {label}", CONFIG.replace("{package_id}", record), expect=expect, **how)


def targets(label: str, project: str, expect: int = 200, **how) -> Case:
    return Case(f"targets, {label}", API + f"projects/{project}/dossier-targets", expect=expect, **how)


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
]
