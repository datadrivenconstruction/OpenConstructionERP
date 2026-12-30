"""Voice: what a recording can become."""

import shipped
from shipped import TABLES, seed

__all__ = ["CASES", "EMPTY", "TABLES", "seed"]

CASES = shipped.cases("/api/v1/voice/targets")
EMPTY = CASES[:1]
