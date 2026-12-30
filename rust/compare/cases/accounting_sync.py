"""The chart templates and tax codes of an accounting export. Data files only, no tables."""

from kit import Case, World

TABLES: list[str] = []
PATH = "/api/v1/accounting-sync/templates"


async def seed(world: World) -> None:
    return None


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
