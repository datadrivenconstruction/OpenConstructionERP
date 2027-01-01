"""Cases for the library of waste factors: the reads, the changes and the conversion."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import Case, World

API = "/api/v1/waste-factors/factors"
ID = "3a5e0000-0000-4000-8000-{:012}"
ONE = f"{API}/{ID.format(0)}"

TABLES = ["oe_waste_factors_factor"]


async def seed(world: World) -> None:
    rows = [("tile", "Fliesen «60x60»", "1.1000", "Schnitt"), ("brick", "Brick", "1.0500", None), ("x", "", "0", None)]
    for at, (category, label, factor, note) in enumerate(rows):
        await world.add(
            "oe_waste_factors_factor", id=ID.format(at), category=category, label=label, factor=Decimal(factor),
            note=note, created_at=datetime(2026, 1, 5, tzinfo=UTC) + timedelta(days=at),
        )  # fmt: skip


EMPTY = [Case("no factors", f"{API}/", check=lambda body: body == [])]

CASES = [
    Case("factors", f"{API}/", check=lambda body: [row["category"] for row in body] == ["brick", "mine", "tile", "x"]),
    Case("one category", f"{API}/?category=tile", check=lambda body: len(body) == 1),
    Case("an empty category", f"{API}/?category=", check=lambda body: len(body) == 4),
    Case("a page", f"{API}/?offset=1&limit=1"),
    Case("too many", f"{API}/?limit=501", expect=422, by="python"),
    Case("one factor", ONE, check=lambda body: body["factor"] == "1.1000"),
    Case("no such factor", f"{API}/{ID.format(9)}", expect=404, by="python"),
    Case("without a sign-in", f"{API}/", who=None, expect=401),
]

BASE = {API + "/{factor_id}": ONE}

TABLE = TABLES[0]
ROOT = "/api/v1/waste-factors"
SEED, APPLY, NEW = f"{ROOT}/seed-defaults", f"{ROOT}/apply", f"{API}/"
MINE = f"{API}/{{mine}}"
PATH = API + "/{factor_id}"
FULL = {"category": " screed ", "label": "Estrich", "factor": "1.25", "note": "n", "tenant_id": ID.format(50)}
LINES = {
    "lines": [
        {"category": "TILE", "net_qty": "12.5"},
        {"category": " brick ", "net_qty": 3.33333},
        {"category": "Dämmung", "net_qty": 0},
    ]
}


async def arrive(world: World) -> None:
    """A factor that only the changes need."""
    world.objects["mine"] = await world.fill(TABLE, category="mine", label="m", factor=Decimal("1.2"), note=None)


async def leave(world: World) -> None:
    await world.db.execute(f"DELETE FROM {TABLE} WHERE id = $1", world.objects["mine"])


def post(name: str, path: str, body=None, expect: int = 201, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, who="admin", method="POST", body=body, expect=expect, **how)


def patch(name: str, path: str, body, expect: int = 200, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, who="admin", method="PATCH", body=body, expect=expect, **how)


def delete(name: str, path: str, expect: int = 204, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, who="admin", method="DELETE", expect=expect, **how)


BODY = {f"POST {API}/": {"category": "c"}, f"PATCH {PATH}": {"label": "l"}, f"POST {APPLY}": LINES}

CASES += [
    post("a new factor", NEW, {"category": "c"}),
    post("a factor with all of it", NEW, FULL),
    post("a factor below one", NEW, {"category": "c", "factor": "0.9"}, 422, by="python"),
    post("a factor without a category", NEW, {"category": "  "}, 422, by="python"),
    patch("rename a factor", MINE, {"label": "new", "category": None}),
    patch("another multiplier", MINE, {"factor": 1.5, "note": "why"}),
    patch("the same multiplier", MINE, {"factor": "1.20"}, leaves={}),
    patch("change an unknown factor", f"{API}/{ID.format(9)}", {}, 404, by="python"),
    delete("delete a factor", MINE, leaves={f"DELETE {TABLE}": 1}),
    delete("delete an unknown factor", f"{API}/{ID.format(9)}", 404, by="python"),
    post("seed the library", SEED),
    post("seed one tenant", f"{SEED}?tenant_id={ID.format(50)}"),
    Case("convert", APPLY, method="POST", body=LINES, leaves={}),
    Case("convert nothing", APPLY, method="POST", body={}, leaves={}),
    Case(
        "convert a negative",
        APPLY,
        method="POST",
        body={"lines": [{"category": "a", "net_qty": -1}]},
        expect=422,
        by="python",
    ),
]
