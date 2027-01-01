"""The captured quotes of a project."""

from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_quote_capture_quote"]
LIST = "/api/v1/quote-capture/projects/{shared}/quotes"
PACKAGE = "7d020000-0000-4000-8000-000000000001"
START = datetime(2026, 5, 6, 7, 8, 9, 120000, tzinfo=UTC)


async def seed(world: World) -> None:
    async def quote(at: int, project: str = "shared", **values: Any) -> None:
        row = {"supplier_name": f"supplier {at}", "created_at": START + timedelta(minutes=at)}
        await world.add("oe_quote_capture_quote", project_id=world.projects[project], **{**row, **values})

    await quote(1, supplier_name="Bäckerei Ö", package_id=PACKAGE, lines='[{"a": 1}, {"a": 2}]', quote_total="12.50")
    await quote(2, package_id=PACKAGE, currency="CHF", original_filename="Angebot 7.pdf", source_kind="pdf")
    await quote(3, lines="null", created_at=START.replace(microsecond=0))
    await quote(4, "foreign")
    for i in range(5, 60):
        await quote(i, "mine")


EMPTY = [Case("no quotes", LIST, check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 50})]
CASES = [
    Case(
        "newest first",
        LIST,
        check=lambda body: (
            [(row["supplier_name"], row["line_count"]) for row in body["items"]]
            == [("supplier 2", 0), ("Bäckerei Ö", 2), ("supplier 3", 0), ("gone", 0)]
        ),
    ),
    Case("of one package", f"{LIST}?package_id={PACKAGE}", check=lambda body: body["total"] == 2),
    Case("of an unknown package", LIST + "?package_id={unknown}", check=lambda body: body["total"] == 0),
    Case("a page", LIST + "?limit=1&offset=1", check=lambda body: len(body["items"]) == 1 and body["total"] == 4),
    Case("a package id that is none", LIST + "?package_id=x", expect=422, by="python"),
    Case("a page that is too long", LIST + "?limit=101", expect=422, by="python"),
]
LARGE = ["/api/v1/quote-capture/projects/{mine}/quotes?limit=100"]


async def arrive(world: World) -> None:
    """A row that only the delete removes."""
    world.objects["gone"] = await world.fill(
        "oe_quote_capture_quote",
        project_id=world.projects["shared"],
        supplier_name="gone",
        status="draft",
        lines="[]",
        created_at=START - timedelta(days=1),
    )


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_quote_capture_quote WHERE id = $1", world.objects["gone"])


CASES += [
    Case(
        "delete",
        "/api/v1/quote-capture/quotes/{gone}",
        method="DELETE",
        expect=204,
        leaves={"DELETE oe_quote_capture_quote": 1},
    ),
    Case("delete twice", "/api/v1/quote-capture/quotes/{gone}", method="DELETE", expect=204, again=404),
    Case(
        "delete, an outsider",
        "/api/v1/quote-capture/quotes/{gone}",
        who="stranger",
        method="DELETE",
        expect=404,
        leaves={},
    ),
    Case(
        "delete an unknown one",
        "/api/v1/quote-capture/quotes/7c2e0000-0000-4000-8041-000000000001",
        method="DELETE",
        expect=404,
        by="python",
    ),
]
