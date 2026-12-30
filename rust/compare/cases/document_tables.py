"""Document tables: the column mappings saved for a project, and the writes on them."""

from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

MAPPING = "oe_document_tables_mapping"
TABLES = [MAPPING]
API = "/api/v1/document-tables/mappings/"
ID = "7c2e0000-0000-4000-8022-{:012d}"
WRITTEN = "d0c70000-0000-4000-8000-0000000000{:02}"
MINE, THEIRS, UNKNOWN = (WRITTEN.format(i) for i in (1, 2, 99))
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


async def seed(world: World) -> None:
    for n, project, name, target, column_map in (
        (1, "shared", "walls \u00dc", "boq", '{"ordinal": "Pos.", "unit": "Einheit"}'),
        (2, "shared", "doors", "requirements", "{}"),
        (3, "shared", "stairs", "boq", '{"quantity": "Qty"}'),
        (4, "foreign", "theirs", "boq", '{"unit": "u"}'),
    ):
        await world.add(
            MAPPING,
            id=ID.format(n),
            created_at=START + timedelta(minutes=n, microseconds=n * 7),
            updated_at=START,
            project_id=world.projects[project],
            name=name,
            target=target,
            column_map=column_map,
            created_by="",
        )
    # What the writes work on.
    for id, project in ((MINE, "mine"), (THEIRS, "foreign")):
        await world.add(
            MAPPING, id=id, project_id=world.projects[project], name="Usual", target="boq",
            column_map='{"Pos": "ordinal", "Text": "description"}', created_by=world.people["ann"],
        )  # fmt: skip


def of(project: str, rest: str = "") -> str:
    return f"{API}?project_id={{{project}}}{rest}"


CASES = [
    Case("mappings", of("shared"), check=lambda body: body["total"] == 3),
    Case("mappings of one target", of("shared", "&target=boq"), check=lambda body: body["total"] == 2),
    Case("mappings page", of("shared", "&offset=1&limit=1")),
    Case("mappings past the end", of("shared", "&offset=9"), who="viewer"),
    Case("mappings of another project", of("mine"), check=lambda body: body["total"] == 1),
    Case("mappings of a foreign project", of("foreign"), expect=404),
    Case("mappings stranger", of("shared"), who="stranger", expect=404),
    Case("mappings of an unknown target", of("shared", "&target=cost"), expect=422, by="python"),
]
EMPTY = [Case("no mappings yet", of("shared"), check=lambda body: body["total"] == 0)]
LARGE = [of("mine")]

ONE = API + "{template_id}"
NEW = {"project_id": "{project_id}", "name": "New", "target": "boq", "column_map": {"Menge": "quantity"}}
BASE = {"DELETE " + ONE: API + MINE}
BODY = {"POST " + API: NEW}


def save(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    if expect != 201:
        how.setdefault("leaves", {})
    return Case(name, API, method="POST", body={**NEW, "project_id": "{mine}", **body}, expect=expect, **how)


def delete(name: str, id: str = MINE, expect: int = 204, who: str = "manager", **how: Any) -> Case:
    if expect not in (204, 0):
        how.setdefault("leaves", {})
    return Case(name, API + id, method="DELETE", expect=expect, who=who, **how)


ADDED, CHANGED, GONE = {f"INSERT {MAPPING}": 1}, {f"UPDATE {MAPPING}": 1}, {f"DELETE {MAPPING}": 1}
CASES += [
    save("a new mapping", {"name": " Ü ", "column_map": {"b": "unit", "a": "quantity"}}, leaves=ADDED),
    save("without columns", {"column_map": {}}, leaves=ADDED),
    save("saved over", {"name": "Usual"}, leaves=CHANGED),
    save("saved as it was", {"name": "Usual", "column_map": {"Text": "description", "Pos": "ordinal"}}, leaves={}),
    save("an unknown field", {"column_map": {"a": "nothing"}}, 422, by="python"),
    save("another key", {"owner": "x"}, 422, by="python"),
    save("in a foreign project", {"project_id": "{foreign}"}, 404),
    save("saved twice", {}, again=201),
    save("saved at once", {"name": "Usual"}, together=4),
    delete("a mapping deleted", leaves=GONE),
    delete("deleted by an editor", expect=403, who="ann"),
    delete("a foreign mapping deleted", THEIRS, 404, "lead"),
    delete("an unknown mapping deleted", UNKNOWN, 404, by="python"),
    delete("deleted twice", again=404),
    delete("deleted at once", expect=0, together=4, statuses=(204, 404), leaves=GONE),
]
