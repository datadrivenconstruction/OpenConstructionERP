"""Cases for the saved column and filter sets of the lists."""

from __future__ import annotations

from kit import Case, Reader, World

API = "/api/v1/list-views/"
SCOPE = f"{API}?scope_key=rfi.list"

TABLES = ["oe_list_views_view"]


async def seed(world: World) -> None:
    full = (
        '{"filters": {"status": "open"}, "columns": ["no", "title"], "widths": {"no": 80},'
        ' "sort": {"key": "no", "dir": "desc"}, "query": {"q": "Tür", "n": 2, "b": true, "l": ["a"], "z": null}}'
    )
    rows = [("Meine", "ann", False, True, full), ("Alle", "lead", True, True, "{}"),
            ("Privat", "lead", False, False, '{"sort": {"key": "a"}}')]  # fmt: skip
    for name, owner, shared, default, state in rows:
        await world.add(
            "oe_list_views_view", tenant_id="workspace", user_id=world.people[owner], scope_key="rfi.list",
            name=name, is_shared=shared, is_default=default, state=state,
        )  # fmt: skip


EMPTY = [Case("no views", SCOPE, check=lambda body: body == [])]

CASES = [
    Case("mine and shared", SCOPE, check=lambda body: [view["is_default"] for view in body] == [False, True]),
    Case("of another", SCOPE, who="lead", check=lambda body: len(body) == 2),
    Case("another screen", f"{API}?scope_key=x.y", check=lambda body: body == []),
    Case("no screen", API, expect=422, by="python"),
    Case("a screen Python refuses", f"{API}?scope_key=a%20b", expect=422, by="python"),
    Case("without a sign-in", SCOPE, who=None, expect=401),
]

QUERY = {API: "?scope_key=rfi.list"}
READERS = {"DELETE /api/v1/list-views/{view_id}": Reader(("ann",), refused=404, admin=False)}


async def arrive(world: World) -> None:
    """A row that only the delete removes."""
    world.objects["gone"] = await world.fill(
        "oe_list_views_view",
        user_id=world.people["ann"],
        tenant_id="workspace",
        scope_key="rfi.gone",
        name="gone",
        state="{}",
    )


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_list_views_view WHERE id = $1", world.objects["gone"])


CASES += [
    Case("delete", "/api/v1/list-views/{gone}", method="DELETE", expect=204, leaves={"DELETE oe_list_views_view": 1}),
    Case("delete twice", "/api/v1/list-views/{gone}", method="DELETE", expect=204, again=404),
    Case(
        "delete, an outsider",
        "/api/v1/list-views/{gone}",
        who="stranger",
        method="DELETE",
        expect=404,
        by="python",
        leaves={},
    ),
    Case(
        "delete an unknown one",
        "/api/v1/list-views/7c2e0000-0000-4000-8041-000000000001",
        method="DELETE",
        expect=404,
        by="python",
    ),
]
