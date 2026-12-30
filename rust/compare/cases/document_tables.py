"""Document tables: the column mappings saved for a project."""

from datetime import UTC, datetime, timedelta

from kit import Case, World

TABLES = ["oe_document_tables_mapping"]
API = "/api/v1/document-tables/mappings/"
ID = "7c2e0000-0000-4000-8022-{:012d}"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


async def seed(world: World) -> None:
    for n, project, name, target, column_map in (
        (1, "shared", "walls \u00dc", "boq", '{"ordinal": "Pos.", "unit": "Einheit"}'),
        (2, "shared", "doors", "requirements", "{}"),
        (3, "shared", "stairs", "boq", '{"quantity": "Qty"}'),
        (4, "foreign", "theirs", "boq", '{"unit": "u"}'),
    ):
        await world.add(
            "oe_document_tables_mapping",
            id=ID.format(n),
            created_at=START + timedelta(minutes=n, microseconds=n * 7),
            updated_at=START,
            project_id=world.projects[project],
            name=name,
            target=target,
            column_map=column_map,
            created_by="",
        )


def of(project: str, rest: str = "") -> str:
    return f"{API}?project_id={{{project}}}{rest}"


CASES = [
    Case("mappings", of("shared"), check=lambda body: body["total"] == 3),
    Case("mappings of one target", of("shared", "&target=boq"), check=lambda body: body["total"] == 2),
    Case("mappings page", of("shared", "&offset=1&limit=1")),
    Case("mappings past the end", of("shared", "&offset=9"), who="viewer"),
    Case("no mappings", of("mine"), check=lambda body: body["total"] == 0),
    Case("mappings of a foreign project", of("foreign"), expect=404),
    Case("mappings stranger", of("shared"), who="stranger", expect=404),
    Case("mappings of an unknown target", of("shared", "&target=cost"), expect=422, by="python"),
]
EMPTY = [Case("no mappings yet", of("shared"), check=lambda body: body["total"] == 0)]
LARGE = [of("mine")]
