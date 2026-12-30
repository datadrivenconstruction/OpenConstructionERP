"""Teams: the vocabularies of the roster and of restricted records."""

import shipped
from shipped import TABLES, seed

__all__ = ["CASES", "EMPTY", "TABLES", "seed"]

CASES = shipped.cases(
    "/api/v1/teams/roster/vocabulary/",
    "/api/v1/teams/roster/vocabulary",
    "/api/v1/teams/entity-types/",
    "/api/v1/teams/entity-types",
)
EMPTY = CASES[:1]
