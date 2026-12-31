"""The chart templates and tax codes of an accounting export. Data files only, no tables."""

from kit import Case, World

TABLES: list[str] = ["oe_acctsync_account_map", "oe_acctsync_tax_map", "oe_acctsync_connection"]
PATH = "/api/v1/accounting-sync/templates"


async def seed(world: World) -> None:
    for number, country, chart in ((1, "DE", "DE-SKR03"), (2, None, "generic")):
        await world.add(
            "oe_acctsync_connection",
            id=f"acc70000-0000-4000-8000-{number:012d}",
            name=f"Ledger {number}",
            provider="journal",
            country_code=country,
            chart_template=chart,
        )


def keys(body: dict) -> set[str]:
    return {row["key"] for row in body["templates"]}


EMPTY = []

CASES = [
    Case("templates, no country", PATH, who="lead", check=lambda body: len(body["tax_codes"]) == 2),
    Case("templates, Germany", PATH + "?country_code=DE", who="lead", check=lambda body: len(body["tax_codes"]) > 2),
    Case("templates, lower case", PATH + "?country_code=de", who="lead"),
    Case("templates, a shared chart", PATH + "?country_code=CI", who="lead", check=lambda body: len(keys(body)) > 1),
    Case("templates, the United Kingdom", PATH + "?country_code=GB", who="lead"),
    Case("templates, India", PATH + "?country_code=IN", who="lead"),
    Case("templates, an unknown country", PATH + "?country_code=ZZ", who="lead"),
    Case("templates, an empty country", PATH + "?country_code=", who="lead"),
    Case("templates, a long code", PATH + "?country_code=DEU", who="lead", expect=422, by="python"),
    Case("templates, no sign-in", PATH, who=None, expect=401),
    Case("templates, a role without the permission", PATH, who="nobody", expect=403),
]

CONNECTION = "acc70000-0000-4000-8000-000000000001"
BARE = "acc70000-0000-4000-8000-000000000002"
MAPPINGS = f"/api/v1/accounting-sync/connections/{CONNECTION}/mappings"
CHART = MAPPINGS + "/template"
ACCOUNT, TAXMAP = "oe_acctsync_account_map", "oe_acctsync_tax_map"


def _send(name: str, path: str, body: dict, expect: int = 200, method: str = "PUT", **how) -> Case:  # noqa: ANN003
    return Case(name, path, method=method, body=body, expect=expect, who=how.pop("who", "admin"), **how)


ROWS = {
    "accounts": [{"category": "bank", "account_code": " 1200 ", "account_name": "Bank «Ü»"}],
    "taxes": [{"tax_code": "ZERO", "direction": "sales", "external_code": "0"}],
}
CASES += [
    _send("save mappings", MAPPINGS, ROWS),
    _send("save nothing", MAPPINGS, {}, leaves={}),
    _send("save an unknown category", MAPPINGS, {"accounts": [{"category": "nope"}]}, 422, leaves={}),
    _send(
        "save a direction that is none", MAPPINGS, {"taxes": [{"tax_code": "x", "direction": "y"}]}, 422, by="python"
    ),
    _send("save for no connection", MAPPINGS[:-10] + "9/mappings", {}, 404, leaves={}),
    _send("save, not an admin", MAPPINGS, ROWS, 403, who="ann", leaves={}),
    _send("fill from the neutral chart", CHART, {"chart_template": "generic"}, method="POST"),
    _send("fill from no chart", CHART, {"chart_template": "nope"}, 422, method="POST", leaves={}),
    _send("fill from a padded chart key", CHART, {"chart_template": " generic "}, 422, method="POST", leaves={}),
    _send("fill from a country's chart", CHART, {"chart_template": "DE-SKR04"}, method="POST"),
    _send(
        "fill a connection without a country",
        MAPPINGS.replace(CONNECTION, BARE) + "/template",
        {"chart_template": "generic"},
        method="POST",
    ),
    _send("fill, not an admin", CHART, {"chart_template": "generic"}, 403, method="POST", who="ann", leaves={}),
]
