"""Pipelines: the list of saved pipelines."""

from datetime import UTC, datetime, timedelta

from kit import Case, World

TABLES = ["oe_pipeline"]
LIST = "/api/v1/pipelines/"
START = datetime(2026, 1, 1, tzinfo=UTC)


async def seed(world: World) -> None:
    async def pipeline(i: int, author: str, project: str | None, graph: str) -> str:
        return await world.add(
            "oe_pipeline",
            name=f"Ablauf {i} – Prüfung",
            description="Mengen → LV" if i == 1 else None,
            project_id=world.projects[project] if project else None,
            created_by=world.people[author],
            graph=graph,
            policy='{"retries": 2}',
            is_published=i == 1,
            updated_at=START + timedelta(hours=i, microseconds=i * 1000),
        )

    await pipeline(1, "ann", "shared", '{"nodes": [{"id": "a"}, {"id": "b"}], "edges": []}')
    await pipeline(2, "ann", None, "{}")
    await pipeline(3, "ben", "shared", '{"nodes": null}')


#: Nothing here can be asked before there are rows to name.
EMPTY: list[Case] = []

CASES = [
    Case("my pipelines", LIST, check=lambda body: [p["node_count"] for p in body] == [0, 2]),
    Case("of one project", LIST + "?project_id={shared}", check=lambda body: len(body) == 1),
    Case("every pipeline", LIST, who="admin", check=lambda body: len(body) == 3),
    Case("none of my own", LIST, who="stranger", check=lambda body: body == []),
    Case("no project id", LIST + "?project_id=nothing", expect=404, by="python"),
]
