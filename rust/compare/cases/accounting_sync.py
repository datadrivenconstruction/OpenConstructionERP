"""The chart templates and tax codes of an accounting export. Data files only, no tables."""

from datetime import UTC, datetime

from kit import Case, Reader, World

TABLES: list[str] = [
    "oe_acctsync_log",
    "oe_acctsync_account_map",
    "oe_acctsync_tax_map",
    "oe_acctsync_connection",
]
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
    for number, status, resolved in ((1, "success", False), (2, "failed", False), (3, "failed", True)):
        await world.add(
            "oe_acctsync_log",
            id=f"acc71000-0000-4000-8000-{number:012d}",
            connection_id="acc70000-0000-4000-8000-000000000001",
            action="push",
            record_type="invoice",
            status=status,
            resolved=resolved,
            amount="10.50",
            created_at=datetime(2026, 3, number, tzinfo=UTC),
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

_BASE = "/api/v1/accounting-sync/"
_ONE = _BASE + "connections/" + CONNECTION
_NONE = _BASE + "connections/" + CONNECTION[:-1] + "9"
CASES += [
    Case("status", _BASE + "status", who="lead", check=lambda body: body["open_failures"] == 1),
    Case("connections", _BASE + "connections", who="lead", check=lambda body: body["total"] == 2),
    Case("connections, a page", _BASE + "connections?offset=1&limit=1", who="lead"),
    Case("connections, too many", _BASE + "connections?limit=201", who="lead", expect=422, by="python"),
    Case("one connection", _ONE, who="lead"),
    Case("no such connection", _NONE, who="lead", expect=404, by="python"),
    Case("its mappings", _ONE + "/mappings", who="lead"),
    Case("its log", _ONE + "/log", who="lead", check=lambda body: body["total"] == 3),
    Case("its failures", _ONE + "/log?status=failed&limit=1", who="lead", check=lambda body: body["total"] == 2),
    Case("log of no connection", _NONE + "/log", who="lead", expect=404, by="python"),
    Case("connections, no sign-in", _BASE + "connections", who=None, expect=401),
]

# The record of the first case is in a project only the lead may open.
READERS = dict.fromkeys(
    (
        "GET /api/v1/accounting-sync/connections/{connection_id}",
        "GET /api/v1/accounting-sync/connections/{connection_id}/log",
    ),
    Reader(("lead",), refused=404),
)
