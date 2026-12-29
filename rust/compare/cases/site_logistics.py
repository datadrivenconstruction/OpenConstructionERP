"""Site logistics: deleting an area of the site plan."""

from typing import Any

from kit import Case, World

TABLES = [
    "oe_site_logistics_area_allocation",
    "oe_site_logistics_laydown_zone",
    "oe_site_logistics_area",
    "oe_site_logistics_stage",
]
AREA = "/api/v1/site-logistics/projects/{shared}/areas/"
OWN = "{area_id_shared}"


async def seed(world: World) -> None:
    for name in ("shared", "own", "foreign", "company", "archived"):
        project = world.projects[name]
        stage = await world.add(
            "oe_site_logistics_stage", project_id=project, code="S1", title="Rohbau", ordinal=1, state="planned"
        )
        for code in ("A1", "A2"):
            area = await world.add(
                "oe_site_logistics_area",
                project_id=project,
                code=code,
                name='Lager "Süd", \\ 1',
                area_kind="storage",
                geometry='{"type": "Polygon", "b": 1, "a": 2}',
                frame="local",
                owner_party="",
            )
            world.objects.setdefault(f"area_id_{name}", area)
            await world.add(
                "oe_site_logistics_area_allocation",
                project_id=project,
                site_area_id=area,
                stage_id=stage,
                area_kind="storage",
                allocated_m2=12,
                use_note="",
            )
            for zone in ("one", "two"):
                await world.add(
                    "oe_site_logistics_laydown_zone", project_id=project, name=zone, site_area_id=area, metadata="{}"
                )


def delete(name: str, area: str, expect: int, who: str = "manager", **how: Any) -> Case:
    return Case(name, AREA + area, who=who, expect=expect, method="DELETE", **how)


EMPTY = [delete("no area yet", OWN, 404, leaves={})]
CASES = [
    delete(
        "an area with allocations and zones",
        OWN,
        204,
        leaves={
            "UPDATE oe_site_logistics_laydown_zone": 2,
            "DELETE oe_site_logistics_area": 1,
            "DELETE oe_site_logistics_area_allocation": 1,
            "INSERT oe_activity_log": 1,
            "INSERT oe_integrations_delivery": 1,
            "UPDATE oe_integrations_delivery": 1,
        },
    ),
    delete("an area of another project", "{area_id_own}", 404, leaves={}),
    delete("a user who only reads", OWN, 403, who="viewer", leaves={}),
    *(
        delete(f"unknown area, {language}", "{nowhere}", 404, headers={"Accept-Language": language}, leaves={})
        for language in ("en", "de", "ru", "zh-TW", "pt-BR", "ar", "xx")
    ),
    delete("an id in capitals", "0B9D0C52-6F0B-4B38-8B1E-0D8A3F0D9A11", 404, by="python"),
    delete("with an idempotency key", OWN, 204, by="python", headers={"Idempotency-Key": "k-1"}),
]
