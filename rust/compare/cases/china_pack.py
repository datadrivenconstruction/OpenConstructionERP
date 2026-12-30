"""China pack: what the pack declares."""

import shipped
from shipped import TABLES, seed

__all__ = ["CASES", "EMPTY", "TABLES", "seed"]

CASES = shipped.cases(
    "/api/v1/china-pack/config/",
    "/api/v1/china-pack/tax/",
)
EMPTY = CASES[:1]
