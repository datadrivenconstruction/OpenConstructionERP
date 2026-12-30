"""AI: the providers the settings page offers."""

import shipped
from shipped import TABLES, seed

__all__ = ["CASES", "EMPTY", "TABLES", "seed"]

CASES = shipped.cases(
    "/api/v1/ai/providers/",
    "/api/v1/ai/providers",
)
EMPTY = CASES[:1]
