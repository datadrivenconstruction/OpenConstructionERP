"""South Africa pack: what the pack declares."""

import shipped
from shipped import TABLES, seed

__all__ = ["CASES", "EMPTY", "TABLES", "seed"]

CASES = shipped.cases(
    "/api/v1/sa-pack/cidb/grades/",
    "/api/v1/sa-pack/config/",
    "/api/v1/sa-pack/provinces/",
    "/api/v1/sa-pack/procurement/pppfa/",
)
EMPTY = CASES[:1]
